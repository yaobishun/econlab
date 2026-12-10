"""Official Antigravity CLI (agy) wrapper for isolated Gemini review calls."""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

_DEFAULT_MODEL = 'gemini-4-neon-high'
_SECRET_TOKENS = ('API_KEY', 'TOKEN', 'SECRET', 'PASSWORD')
_ALLOWED_TOOLS = ('read_file', 'view_file', 'list_dir')
_PATH_KEYS = ('path', 'file', 'dir')
_BASE_DENY = ('command(*)', 'write_file(*)', 'read_url(*)', 'execute_url(*)', 'mcp(*)')
_ERROR_PREFIX = {
    'missing': '未找到 Antigravity CLI（agy）',
    'login': 'Gemini 未登录或认证已失效，请运行 agy 完成登录',
    'quota': 'Gemini 额度已用尽或触发速率限制',
    'timeout': 'Gemini 调用超时',
    'isolation': 'Gemini 隔离检查未通过',
    'protocol': 'Gemini CLI 返回格式异常',
    'failed': 'Gemini 调用失败',
}

_status_lock = threading.Lock()
_status_cache: dict | None = None
_status_at = 0.0


class GeminiError(RuntimeError):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def _clean_env() -> dict[str, str]:
    return {
        k: v for k, v in os.environ.items()
        if not any(tok in k.upper() for tok in _SECRET_TOKENS)
    }


def _popen_kwargs() -> dict:
    if os.name == 'nt':
        return {'creationflags': subprocess.CREATE_NO_WINDOW}
    # Start a new session on POSIX so killpg terminates the whole process tree.
    return {'start_new_session': True}


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == 'nt':
        # Run taskkill before proc.kill(): if the parent PID disappears first,
        # taskkill may fail to locate and terminate orphaned child processes.
        try:
            subprocess.run(
                ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _rmtree(path: Path) -> None:
    # Windows may hold cwd/file handles briefly after taskkill returns.
    for attempt in range(15):
        if not path.exists():
            return
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt == 14:
                shutil.rmtree(path, ignore_errors=True)
                return
            time.sleep(0.05 * min(attempt + 1, 4))


def _stringify(val) -> str:
    if val is None:
        return ''
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False)


def _classify_kind(text: str, default: str) -> str:
    if not text:
        return default
    # Collapse underscores and whitespace so codes like RESOURCE_EXHAUSTED match.
    norm = re.sub(r'[_\s]+', ' ', text.lower())
    if (
        any(p in norm for p in (
            'authentication required', 'not logged in', 'not signed in',
            'please sign in', 'please log in', 'login required',
            'sign in required', 'unauthenticated',
        ))
        or re.search(r'(?<![.\w])401(?!\w)', text)
    ):
        return 'login'
    if (
        any(p in norm for p in (
            'quota', 'rate limit', 'resource exhausted',
            'limit reached', 'too many requests',
        ))
        or re.search(r'(?<![.\w])429(?!\w)', text)
    ):
        return 'quota'
    return default


def _format_error(kind: str, raw: str = '', detail: str = '') -> GeminiError:
    prefix = _ERROR_PREFIX.get(kind, 'Gemini 调用异常')
    snippet = raw.strip()[:300]
    if snippet:
        return GeminiError(kind, f'{prefix}：{snippet}')
    if detail:
        return GeminiError(kind, f'{prefix}（{detail}）。')
    return GeminiError(kind, f'{prefix}。')


def executable() -> list[str]:
    override = os.environ.get('ECONLAB_AGY_BIN')
    if override:
        p = Path(override)
        if not p.is_file():
            raise GeminiError('missing', f'ECONLAB_AGY_BIN 指定的文件不存在：{override}')
        full = os.path.abspath(p)
        return [sys.executable, full] if p.suffix.lower() == '.py' else [full]
    found = shutil.which('agy')
    if found:
        return [os.path.abspath(found)]
    local_app_data = os.environ.get('LOCALAPPDATA') or (
        str(Path.home() / 'AppData' / 'Local') if os.name == 'nt' else ''
    )
    if local_app_data:
        candidate = Path(local_app_data) / 'agy' / 'bin' / 'agy.exe'
        if candidate.is_file():
            return [str(candidate)]
    raise GeminiError(
        'missing',
        '未找到 Antigravity CLI（agy）。请先安装官方 agy 命令行工具并登录账户，确保 agy 在 PATH 或 %LOCALAPPDATA%\\agy\\bin\\agy.exe。',
    )


def _run_short(args: list[str], timeout: float = 30.0) -> tuple[int, str, str]:
    cmd = [*executable(), *args]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            env=_clean_env(),
            **_popen_kwargs(),
        )
    except FileNotFoundError as exc:
        raise GeminiError('missing', f'未找到可执行的 agy 程序：{exc}') from exc
    except OSError as exc:
        raise _format_error('failed', str(exc)) from exc
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_tree(proc)
        raise GeminiError('timeout', f'执行 agy {" ".join(args)} 超时（超过 {timeout} 秒）。') from exc
    return proc.returncode, out, err


def version() -> str:
    code, out, err = _run_short(['--version'], timeout=30.0)
    ver = out.strip() or err.strip()
    if code != 0:
        combined = f'{out}\n{err}'.strip()
        raise _format_error(_classify_kind(combined, 'failed'), combined, f'退出码 {code}')
    if not ver:
        raise GeminiError('protocol', 'agy --version 未返回版本号。')
    return ver


def _parse_json_obj(text: str) -> dict | None:
    s = text.lstrip('\ufeff').strip()
    if not s:
        return None
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        for line in reversed(s.splitlines()):
            line = line.strip()
            if line.startswith('{'):
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        return obj
                except ValueError:
                    continue
        return None


def limits() -> list[dict]:
    _, out, err = _run_short(['usage', '--json'], timeout=30.0)
    combined = f'{out}\n{err}'.strip()
    data = _parse_json_obj(out)
    groups = None
    if isinstance(data, dict):
        cmd_obj = data.get('command')
        if isinstance(cmd_obj, dict):
            data_obj = cmd_obj.get('data')
            if isinstance(data_obj, dict) and isinstance(data_obj.get('groups'), list):
                groups = data_obj['groups']
    gemini_groups = [
        g for g in (groups or [])
        if isinstance(g, dict) and 'gemini' in str(g.get('name', '')).lower()
    ]
    if not gemini_groups:
        if _classify_kind(combined, '') == 'login':
            raise _format_error('login', combined)
        raise _format_error('protocol', combined, '未找到 Gemini 额度信息')
    items: list[dict] = []
    for grp in gemini_groups:
        buckets = grp.get('buckets')
        if not isinstance(buckets, list):
            raise _format_error('protocol', combined, 'Gemini 额度分组格式无效')
        for b in buckets:
            if not isinstance(b, dict) or not all(k in b for k in ('id', 'name', 'window')):
                raise _format_error('protocol', combined, 'Gemini 额度条目缺少字段')
            frac = b.get('remaining_fraction', 0.0)
            if isinstance(frac, bool) or not isinstance(frac, (int, float)):
                raise _format_error('protocol', combined, 'Gemini 剩余额度比例格式无效')
            reset = b.get('reset_time')
            if reset is not None and not isinstance(reset, str):
                raise _format_error('protocol', combined, 'Gemini 额度重置时间格式无效')
            items.append({
                'id': str(b['id']),
                'name': str(b['name']),
                'window': str(b['window']),
                'remaining_percent': round(float(frac) * 100.0, 1),
                'reset_time': reset or None,
            })
    return items


def _copy_status(s: dict) -> dict:
    return {**s, 'limits': [dict(x) for x in s['limits']]}


def status(force: bool = False) -> dict:
    global _status_cache, _status_at
    with _status_lock:
        if not force and _status_cache is not None and (time.monotonic() - _status_at) < 60.0:
            return _copy_status(_status_cache)
        try:
            executable()
        except Exception as exc:
            res = {'available': False, 'connected': False, 'version': '', 'limits': [], 'error': str(exc)}
            _status_cache = res
            _status_at = time.monotonic()
            return _copy_status(res)
        ver = ''
        try:
            ver = version()
        except GeminiError as exc:
            if exc.kind == 'missing':
                res = {'available': False, 'connected': False, 'version': '', 'limits': [], 'error': str(exc)}
                _status_cache = res
                _status_at = time.monotonic()
                return _copy_status(res)
        except Exception:
            pass
        try:
            lim = limits()
            res = {'available': True, 'connected': True, 'version': ver, 'limits': lim, 'error': ''}
        except GeminiError as exc:
            res = {
                'available': exc.kind != 'missing',
                'connected': False,
                'version': ver,
                'limits': [],
                'error': str(exc),
            }
        except Exception as exc:
            res = {'available': True, 'connected': False, 'version': ver, 'limits': [], 'error': str(exc)}
        _status_cache = res
        _status_at = time.monotonic()
        return _copy_status(res)


def models() -> list[dict]:
    code, out, err = _run_short(['models'], timeout=30.0)
    clean = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', out)
    items: list[dict] = []
    for raw_line in clean.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        model_id, label = parts[0], parts[1].strip()
        if model_id.startswith('gemini-') and 'orchestrator' not in model_id.lower() and label:
            items.append({'model': model_id, 'name': label})
    if not items:
        combined = f'{out}\n{err}'.strip()
        if code != 0 or _classify_kind(combined, '') in ('login', 'quota'):
            raise _format_error(_classify_kind(combined, 'failed' if code != 0 else 'protocol'), combined, f'退出码 {code}')
    return items


def open_login() -> None:
    global _status_cache
    cmd = executable()
    if os.name != 'nt':
        raise GeminiError('login', '当前系统不支持自动弹出登录窗口，请在终端中运行 agy 完成登录。')
    try:
        subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_CONSOLE, env=_clean_env())
    except OSError as exc:
        raise _format_error('failed', str(exc)) from exc
    with _status_lock:
        _status_cache = None


def _validate_images(images) -> list[tuple[int, str, bytes]]:
    if images is None:
        return []
    if isinstance(images, (str, bytes, dict)):
        raise ValueError('images 必须是图像条目列表')
    parsed: list[tuple[int, str, bytes]] = []
    seen_pages: set[int] = set()
    for item in images:
        if not isinstance(item, dict):
            raise ValueError('PDF页面图像条目格式无效')
        page = item.get('page')
        if type(page) is not int or page < 1:
            raise ValueError(f'PDF页面编号无效：{page!r}')
        if page in seen_pages:
            raise ValueError(f'重复的PDF页面编号：{page}')
        seen_pages.add(page)
        url = item.get('url')
        if not isinstance(url, str):
            raise ValueError('PDF页面图像缺少有效的 data URL')
        if url.startswith('data:image/jpeg;base64,'):
            ext = 'jpg'
        elif url.startswith('data:image/png;base64,'):
            ext = 'png'
        else:
            raise ValueError('PDF页面图像仅支持 data:image/jpeg;base64 或 data:image/png;base64')
        b64_data = url.split(',', 1)[1]
        if not b64_data:
            raise ValueError('PDF页面图像内容为空')
        try:
            raw = base64.b64decode(b64_data, validate=True)
        except Exception as exc:
            raise ValueError('PDF页面图像 base64 编码无效') from exc
        if not raw:
            raise ValueError('PDF页面图像内容为空')
        parsed.append((page, f'page-{page}.{ext}', raw))
    return parsed


def _resolve_tool_path(raw: str, ws: Path) -> Path:
    s = raw.strip()
    if s.lower().startswith('file://'):
        u = urllib.parse.urlsplit(s)
        p_str = urllib.parse.unquote(u.path or '')
        if u.netloc and u.netloc.lower() != 'localhost':
            p_str = f'{u.netloc}{p_str}'
        elif os.name == 'nt' and len(p_str) >= 3 and p_str[0] == '/' and p_str[2] == ':':
            p_str = p_str[1:]
        p = Path(p_str)
    else:
        p = Path(s)
    if p.drive and not p.root:
        # Reject Windows drive-relative paths (e.g. C:foo) so resolution cannot depend on host cwd.
        raise ValueError('Drive-relative path is not allowed')
    return (ws / p).resolve()


def _audit_tool(su: dict, ws: Path) -> tuple[str | None, GeminiError | None]:
    if su.get('state') != 'DONE':
        return None, None
    info = su.get('tool_info') if isinstance(su.get('tool_info'), dict) else {}
    name = str(su.get('tool_name') or info.get('name') or '').strip()
    if not name or name == 'finish':
        return None, None
    if info.get('error') or su.get('error'):
        return None, None
    if not name.startswith(_ALLOWED_TOOLS):
        return None, GeminiError('isolation', f'Gemini 隔离检查未通过：禁止调用工具 {name}。')
    params = info.get('parameters')
    if params is None or params == '':
        params = {}
    elif isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return None, GeminiError('isolation', f'Gemini 隔离检查未通过：工具 {name} 参数无法解析。')
    if not isinstance(params, dict):
        return None, GeminiError('isolation', f'Gemini 隔离检查未通过：工具 {name} 参数格式异常。')
    checked = False
    for key, val in params.items():
        if not any(tok in str(key).lower() for tok in _PATH_KEYS):
            continue
        candidates = [val] if isinstance(val, str) else (
            [x for x in val if isinstance(x, str)] if isinstance(val, (list, tuple)) else []
        )
        for cand in candidates:
            checked = True
            try:
                resolved = _resolve_tool_path(cand, ws)
            except (OSError, ValueError):
                return None, GeminiError('isolation', f'Gemini 隔离检查未通过：工具 {name} 路径无效。')
            if not resolved.is_relative_to(ws):
                return None, GeminiError('isolation', f'Gemini 隔离检查未通过：工具 {name} 访问了工作区之外的路径。')
    if not checked:
        # Without a path we cannot tell what was read; treat an unknown parameter layout as a breach.
        return None, GeminiError('isolation', f'Gemini 隔离检查未通过：无法确认工具 {name} 读取的位置。')
    return name, None


def ask(
    prompt: str,
    schema: dict,
    images: list[dict] | None = None,
    model: str | None = None,
    check=None,
    on_text=None,
    timeout: float = 1800,
    deny_roots=(),
) -> dict:
    if not isinstance(prompt, str):
        raise ValueError('prompt 必须是字符串')
    if not isinstance(schema, dict):
        raise ValueError('schema 必须是 JSON Schema 字典')
    parsed_images = _validate_images(images)
    if isinstance(deny_roots, (str, bytes, os.PathLike)):
        raise ValueError('deny_roots 必须是路径序列')
    resolved_roots = [Path(r).resolve() for r in (deny_roots or ())]

    effective_model = model or _DEFAULT_MODEL
    ws = Path(tempfile.mkdtemp(prefix='econlab-gemini-')).resolve()
    try:
        for rp in resolved_roots:
            if ws == rp or ws.is_relative_to(rp):
                raise ValueError(f'deny_roots 不能包含临时工作目录：{rp}')

        cmd_prefix = executable()
        schema_path = ws / 'schema.json'
        schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding='utf-8')
        for _, fname, raw in parsed_images:
            (ws / fname).write_bytes(raw)

        if parsed_images:
            listing = '、'.join(f'{fname}（原PDF第{page}页，绝对页码）' for page, fname, _ in parsed_images)
            full_prompt = (
                f'{prompt}\n\n'
                f'附带PDF页面图像文件（位于当前工作目录）：{listing}。'
                f'请使用读文件工具（read_file）打开并查看上述页面图像文件；'
                f'严禁联网搜索，严禁读取或访问除上述图像文件以外的任何其他文件。'
                f'回答中引用原文时只写页码，不要写文件名、本机路径或链接。'
            )
        else:
            full_prompt = prompt

        deny_rules = [*_BASE_DENY, *(f'read_file({rp.as_posix()})' for rp in resolved_roots)]
        settings_json = json.dumps({'permissions': {'deny': deny_rules}}, ensure_ascii=False)
        cmd = [
            *cmd_prefix,
            '--model', effective_model,
            '--input-format', 'stream-json',
            '--output-format', 'stream-json',
            '--json-schema', str(schema_path),
            '--disable-slash-commands',
            '--settings', settings_json,
        ]
        stdin_line = (
            json.dumps({'event': 'user', 'message': {'content': full_prompt}}, ensure_ascii=False)
            .replace('\u2028', '\\u2028')
            .replace('\u2029', '\\u2029')
            + '\n'
        )

        effective_timeout = 1800.0 if timeout is None else float(timeout)
        start = time.monotonic()
        deadline = start + effective_timeout
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(ws),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1,
                env=_clean_env(),
                **_popen_kwargs(),
            )
        except FileNotFoundError as exc:
            raise GeminiError('missing', f'未找到可执行的 agy 程序：{exc}') from exc
        except OSError as exc:
            raise _format_error('failed', str(exc)) from exc

        wake = threading.Event()
        stdout_done = threading.Event()
        text_chunks: list[str] = []
        tools: list[str] = []
        opened: set[int] = set()
        result_box: list[dict] = []
        isolation_box: list[GeminiError] = []
        stderr_box = ['']

        # Write stdin in a separate thread so large prompts never deadlock against stdout/stderr pipes.
        def _write_stdin() -> None:
            assert proc.stdin is not None
            try:
                proc.stdin.write(stdin_line)
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            finally:
                try:
                    proc.stdin.close()
                except (OSError, ValueError):
                    pass

        def _read_stdout() -> None:
            assert proc.stdout is not None
            try:
                while line := proc.stdout.readline():
                    s = line.lstrip('\ufeff').strip()
                    if not s or not s.startswith('{'):
                        continue
                    try:
                        obj = json.loads(s)
                    except ValueError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    ev = obj.get('event')
                    if ev == 'step_update':
                        su = obj.get('step_update') if isinstance(obj.get('step_update'), dict) else obj
                        if su.get('step_type') == 'tool':
                            tname, iso_err = _audit_tool(su, ws)
                            if iso_err is not None:
                                isolation_box.append(iso_err)
                                wake.set()
                                return
                            if tname:
                                tools.append(tname)
                                used = json.dumps((su.get('tool_info') or {}).get('parameters'), ensure_ascii=False)
                                opened.update(page for page, fname, _ in parsed_images if fname in used)
                        delta = su.get('text_delta')
                        if isinstance(delta, str) and delta:
                            text_chunks.append(delta)
                            if on_text is not None:
                                full_so_far = ''.join(text_chunks)
                                try:
                                    on_text(full_so_far)
                                except Exception:
                                    pass
                    elif ev == 'result':
                        res = obj.get('result') if isinstance(obj.get('result'), dict) else obj
                        result_box.append(res)
            except (OSError, ValueError):
                pass
            finally:
                stdout_done.set()
                wake.set()

        def _read_stderr() -> None:
            assert proc.stderr is not None
            tail = ''
            try:
                while chunk := proc.stderr.read(4096):
                    tail = (tail + chunk)[-4000:]
            except (OSError, ValueError):
                pass
            stderr_box[0] = tail

        t_in = threading.Thread(target=_write_stdin, daemon=True)
        t_out = threading.Thread(target=_read_stdout, daemon=True)
        t_err = threading.Thread(target=_read_stderr, daemon=True)
        t_out.start()
        t_err.start()
        t_in.start()

        try:
            while True:
                if check is not None:
                    check()
                if isolation_box:
                    raise isolation_box[0]
                if stdout_done.is_set() and proc.poll() is not None:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise GeminiError('timeout', f'Gemini 审核调用超时（超过 {effective_timeout:g} 秒）。')
                wake.wait(min(0.2, remaining))
                wake.clear()

            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
            t_in.join(timeout=1.0)
            if isolation_box:
                raise isolation_box[0]
        except BaseException:
            _kill_tree(proc)
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
            t_in.join(timeout=1.0)
            raise
        finally:
            for th, stream in ((t_in, proc.stdin), (t_out, proc.stdout), (t_err, proc.stderr)):
                if stream is not None and not th.is_alive():
                    try:
                        stream.close()
                    except (OSError, ValueError):
                        pass

        stderr_tail = stderr_box[0]
        if not result_box:
            kind = _classify_kind(stderr_tail, 'protocol')
            raise _format_error(kind, stderr_tail, f'退出码 {proc.returncode}')

        res = result_box[-1]
        if res.get('status') != 'SUCCESS':
            parts = [_stringify(res.get('error')), _stringify(res.get('response')), stderr_tail.strip()]
            combined = ' | '.join(p for p in parts if p)
            kind = _classify_kind(combined, 'failed')
            raise _format_error(kind, combined, f'状态 {res.get("status")}')

        structured = res.get('structured_output')
        if not isinstance(structured, dict):
            raise _format_error(_classify_kind(stderr_tail, 'protocol'), _stringify(res.get('response')) or stderr_tail, '缺少 structured_output 对象')

        return {
            'answer': structured,
            'model': effective_model,
            'usage': res.get('usage') if isinstance(res.get('usage'), dict) else {},
            'conversation_id': str(res.get('conversation_id') or ''),
            'seconds': round(time.monotonic() - start, 3),
            'tools': tools,
            'pages_opened': sorted(opened),
        }
    finally:
        _rmtree(ws)
