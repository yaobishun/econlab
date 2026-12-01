// Display formatting for model-written prose (knowledge cards, methods, chat, reports).
// - LaTeX segments ($…$, $$…$$, \(…\), \[…\]) are left intact for KaTeX auto-render in app.js.
// - `code` spans become <code>, which KaTeX ignores, so identifiers are never read as math.
// - Older records wrote math as plain text (x_i, x^(1−α), λ_{ni|n}); those get real
//   sub/superscripts. Subscripts need a 1–3 letter base and a 1–4 character index, so
//   identifiers such as grid_calibration or Helpman_E stay as written.
// Display only: stored records are never rewritten.
const RICH_SEGMENT=/(`[^`\n]+`|\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$[^$\n]+?\$)/;
const SCRIPT_TOKEN=/^(?:[-−+]?[0-9]+(?:\.[0-9]+)?|[-−+]?[A-Za-zͰ-Ͽ][0-9′']*)/;
// Index: digits, up to 3 lowercase letters (ni, nio) or one capital plus a lowercase (Ms, Rn).
// An adjacent capital or Greek letter starts the next factor (w_nL_n, κ_niQ_n, ŵ_iλ_i).
// Genuinely ambiguous runs such as L_nb_n are left as written rather than guessed.
const SUB_TOKEN=/^(?:[0-9]{1,3}|[a-z]{1,3}|[A-Z][a-z]?)(?![0-9a-z_])/;
const SCRIPT_CLOSE={'(':')','[':']','{':'}'};

function scriptArgument(s,i,kind){
  const open=s[i];
  if(SCRIPT_CLOSE[open]){
    let depth=0;
    for(let j=i;j<s.length;j++){
      if('([{'.includes(s[j]))depth++;
      else if(')]}'.includes(s[j])&&--depth===0)return s[j]===SCRIPT_CLOSE[open]&&j>i+1?[s.slice(i+1,j),j+1]:null;
    }
    return null;
  }
  const m=(kind==='_'?SUB_TOKEN:SCRIPT_TOKEN).exec(s.slice(i));
  return m?[m[0],i+m[0].length]:null;
}

function subscriptBase(s,i,floor){
  // The base is the letter run before "_", but never reaches back into a converted script
  // (in w_nL_n the base of the second subscript is L, not nL).
  let k=i-1,n=0;
  while(k>=floor&&/[A-Za-zͰ-Ͽ̀-ͯĀ-ſ]/.test(s[k])){k--;n++}
  return n>=1&&n<=3&&(k<floor||!/[0-9A-Za-z_]/.test(s[k]??''));
}

function plainMath(s){
  let out='',i=0,floor=0;
  while(i<s.length){
    const c=s[i];
    if((c==='^'||c==='_')&&i>0&&!/\s/.test(s[i-1])&&(c==='^'||subscriptBase(s,i,floor))){
      const arg=scriptArgument(s,i+1,c);
      if(arg){const tag=c==='^'?'sup':'sub';out+=`<${tag}>${plainMath(arg[0])}</${tag}>`;i=floor=arg[1];continue}
    }
    out+=esc(c);i++;
  }
  return out;
}

// Model answers use Markdown **bold** for headings; other Markdown is left as text.
function plainProse(s){
  return s.split(/\*\*([^*\n]+)\*\*/).map((part,i)=>i%2?`<strong>${plainMath(part)}</strong>`:plainMath(part)).join('');
}

function richText(value){
  const parts=String(value??'').split(RICH_SEGMENT);
  return parts.map((part,i)=>{
    if(i%2===0)return plainProse(part);
    if(part[0]==='`')return `<code>${esc(part.slice(1,-1))}</code>`;
    return esc(part);
  }).join('');
}
