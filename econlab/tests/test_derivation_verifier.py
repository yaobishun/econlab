"""Focused expression, rewrite, numeric and isolated-worker contract tests."""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import derivation
import derivation_verifier as verifier
from tests import fixture_derivation as fx


def symbols():
    return [fx.sym('x','quantity'),fx.sym('y','parameter'),fx.sym('t','integration variable','variable'),
            fx.sym('N','number of locations','size','positive_integer'),
            *(fx.sym(i,'location','index','positive_integer',range='N') for i in ('n','i','k')),
            fx.sym('w','price',indices=['n']),fx.sym('d','distance',indices=['n','i']),
            fx.sym('F','unknown function','function',indices=['t'])]


def claim(sid,results,check,premises=('A',)):
    return fx.step(sid,'algebra',sid,premises,results,[check],operation='substitute and simplify')


def document(steps):
    return {'scope':{'sections':['3'],'notes':''},'paper_equations':[],'symbols':symbols(),'notes':'',
            'assumptions':[fx.assumption('A','other','Feasible positive quantities',[fx.eq('x**2','y**2')])],
            'steps':steps}


class Parser(unittest.TestCase):
    def test_allowed_syntax_and_rejections(self):
        expr='-x+Rational(1,2)*log(exp(sqrt(y)))/Abs(x)**2+Min(pi,E)-Max(oo,gamma(x))'
        self.assertEqual(verifier.inspect_expression(expr,symbols()),({'x','y'},set()))
        self.assertEqual(verifier.inspect_expression('F(x)',symbols()),({'F','x'},set()))
        for source in ('w[n].real','F(x)[0]','(lambda z:z)(x)','[x for k in w]',
                       "__import__('sys')","f'{x}'",'exp(x=x)','(x := 1)','x//2','True','[x][0]'):
            with self.subTest(source=source),self.assertRaises(verifier.ExpressionError) as cm:
                verifier.inspect_expression(source,symbols())
            self.assertEqual(cm.exception.code,'parse_error',source)

    def test_free_indices_arity_and_scalar_broadcast(self):
        inspect=lambda s: verifier.inspect_expression(s,symbols())[1]
        self.assertEqual(inspect('Sum(d[n,k],(k,1,N))+w[k]'),{'n','k'})
        self.assertEqual(inspect('Product(Sum(d[n,i],(i,1,N)),(n,1,N))'),set())
        for source,code in [('x[n]','index_arity'),('w','index_arity'),('d[n]','index_arity'),
                            ('F(x,y)','index_arity'),('w[u]','undeclared_symbol')]:
            with self.subTest(source=source),self.assertRaises(verifier.ExpressionError) as cm:
                inspect(source)
            self.assertEqual(cm.exception.code,code)
        doc=document([fx.step('s','definition','price',['A'],[fx.eq('w[n]','1')])])
        self.assertEqual(derivation.validate(doc),[])
        doc['steps'][0]['results'][0]['rhs']='w[i]'
        issues=derivation.validate(doc)
        self.assertEqual([(i['code'],i['step_id'],i['path']) for i in issues],
                         [('index_mismatch','s','steps[0].results[0]')])

    def test_constant_and_function_shadowing(self):
        import sympy as sp
        ctx=verifier.Expressions(symbols())
        self.assertEqual(ctx.parse('pi+E'),sp.pi+sp.E)
        names=['pi','E','gamma']
        ctx=verifier.Expressions(symbols()+[fx.sym(n,'economic parameter') for n in names])
        for name in names:
            self.assertIsInstance(ctx.parse(name),sp.Symbol)
            self.assertEqual(ctx.parse(name).name,name)
        self.assertEqual(ctx.parse('gamma(x)').func,sp.gamma)
        ctx=verifier.Expressions(symbols()+[fx.sym('gamma','technology','function',indices=['t'])])
        self.assertNotEqual(ctx.parse('gamma(x)').func,sp.gamma)


class Rewrite(unittest.TestCase):
    def test_diagonal_and_expanded_sum(self):
        ctx=verifier.Expressions(symbols())
        parse=ctx.parse
        rules=ctx.rules([(parse('d[n,n]'),parse('1'))])
        self.assertEqual(ctx.rewrite(parse('d[2,2]'),rules),1)
        self.assertEqual(ctx.rewrite(parse('d[1,2]'),rules),parse('d[1,2]'))
        self.assertEqual(ctx.expand(parse('Sum(d[k,2],(k,1,N))'),rules),parse('d[1,2]+1+d[3,2]'))

    def test_rename_binders_in_replacement_and_surrounding_expression(self):
        ctx=verifier.Expressions(symbols())
        parse=ctx.parse
        rules=ctx.rules([(parse('w[n]'),parse('Sum(d[n,k],(k,1,N))'))])
        expr=ctx.rewrite(parse('w[k]'),rules)
        self.assertIn(parse('k'),expr.free_symbols)
        self.assertEqual(ctx.expand(expr),parse('d[k,1]+d[k,2]+d[k,3]'))
        rules=ctx.rules([(parse('w[n]'),parse('d[n,k]'))])
        expr=ctx.rewrite(parse('Sum(w[n],(k,1,N))'),rules)
        self.assertIn(parse('k'),expr.free_symbols)
        self.assertEqual(ctx.expand(expr),parse('3*d[n,k]'))

    def test_fixpoint_and_recursive_rule(self):
        ctx=verifier.Expressions(symbols())
        parse=ctx.parse
        rules=ctx.rules([(parse('x'),parse('y+1')),(parse('w[n]'),parse('x'))])
        self.assertEqual(ctx.rewrite(parse('w[2]'),rules),parse('y+1'))
        with self.assertRaises(verifier.ExpressionError) as cm:
            ctx.rules([(parse('d[n,i]'),parse('d[i,n]+1'))])
        self.assertEqual(cm.exception.code,'check_error')


class Checks(unittest.TestCase):
    def test_machine_checks_and_counterexamples(self):
        def opt(value):
            return fx.check('optimization',objective='-(x-y)**2',sense='max',choice_variables=['x'],
                            solution=[fx.eq('x',value)])
        steps=[]
        for suffix,good in [('ok',True),('bad',False)]:
            checks=[
                ('identity',fx.eq('x*(y+1)','x*y+x' if good else 'x*y'),fx.check('identity')),
                ('numeric',fx.eq('Integral(exp(-t),(t,0,oo))','1' if good else '2'),fx.check('numeric')),
                ('solve',fx.eq('x','y' if good else '-y'),fx.check('solve',solve_from=['A'],unknowns=['x'])),
                ('optimization',fx.eq('x','y' if good else 'y+1'),opt('y' if good else 'y+1')),
                ('homogeneity',fx.eq('x*y','y*x'),fx.check('homogeneity',result_index=-1,expression='x*y',
                                                           scaled=['x','y'],degree='2' if good else '1'))]
            for name,eq,check in checks:
                steps.append(claim(name+'_'+suffix,[eq],check))
                # A homogeneity invariant proves no result by itself; the result needs its own check.
                if name=='homogeneity':steps[-1]['checks'].append(fx.check('identity'))
        steps.extend([claim('wrong_second_result',[fx.eq('x','y'),fx.eq('2*x','3*y')],opt('y')),
                      claim('unknown_function',[fx.eq('F(x)','1')],fx.check('numeric')),
                      claim('nonfinite',[fx.eq('1/0','0')],fx.check('numeric')),
                      claim('small_scale',[fx.eq('1e-12*x','2e-12*x')],fx.check('numeric')),
                      claim('last_index',[fx.eq('Max(n-2,0)*w[n]','0')],fx.check('numeric',sizes=[('N',3)]))])
        report=derivation.verify(document(steps),use_cache=False)
        for step in steps:
            sid=step['id']
            entry=report['steps'][sid]
            with self.subTest(step=sid):
                self.assertEqual(entry['issues'],[])
                check=entry['checks'][0]
                self.assertEqual(set(check),{'index','kind','status','method','message','counterexample','max_rel_error','seconds'})
                if sid in ('unknown_function','nonfinite'):
                    self.assertEqual(check['status'],'inconclusive',check)
                elif sid.endswith('_ok'):
                    self.assertEqual(check['status'],'pass',check)
                else:
                    self.assertEqual(check['status'],'fail',check)
                    self.assertTrue(check['counterexample'],check)
        last=report['steps']['last_index']['checks'][0]
        self.assertEqual(last['counterexample']['indices'],{'n':3})
        self.assertIn('w[3]',last['counterexample']['symbols'])

    def test_worker_timeout_recovers_for_next_check(self):
        steps=[claim('slow',[fx.eq('Sum(x**k,(k,1,100000))','x')],fx.check('numeric')),
               claim('fast',[fx.eq('x+x','2*x')],fx.check('numeric'))]
        start=time.monotonic()
        results=list(verifier.run_checks(document(steps),[('slow',0),('fast',0)],timeout=.5,document_timeout=20))
        self.assertEqual([sid for sid,_ in results],['slow','fast'])
        slow,fast=[r for _,r in results]
        self.assertEqual(slow['status'],'inconclusive',slow)
        self.assertIn('timeout',slow['message'].lower())
        self.assertEqual(fast['status'],'pass',fast)
        self.assertLess(time.monotonic()-start,30)


if __name__=='__main__':unittest.main()
