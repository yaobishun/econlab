"""QSE-like derivation chain fixture (Redding & Rossi-Hansberg 2017, Section 3 core).

Equation labels follow this fixture's own numbering; the math was checked
independently (numeric identities to 1e-15). Interface: docs/derivation-p1.md.
"""
import copy,json
from pathlib import Path

SEED=Path(__file__).resolve().parents[1]/'lemmas_seed.json'
DETAIL={'defines':[],'objective_latex':'','choice_variables':[],'constraints_latex':[],'lagrangian_latex':'','focs_latex':[],'multiplier_elimination_latex':[],'solution_latex':'',
    'lemma_id':'','lemma_revision':0,'generalization':'','unknowns':[],'equations':[],'numeraire':'','existence_conditions_latex':[],
    'why_numeric':'','iteration_latex':[],'damping':'','stopping_rule':'','hat_definitions_latex':[],'welfare_cross_check':''}
QUOTE='Quantitative spatial model equations'
REF=[{'page':1,'quote':QUOTE,'asset_id':''}]


def eq(lhs,rhs):return {'lhs':lhs,'rhs':rhs}
def use(*ids):return [{'step':i,'direction':'forward'} for i in ids]


def check(kind,result_index=0,uses=(),solve_from=(),unknowns=(),sizes=(),objective='',sense='',constraints=(),choice_variables=(),multipliers=(),solution=(),expression='',scaled=(),degree='',note=''):
    return {'kind':kind,'result_index':result_index,'use':use(*uses),'solve_from':list(solve_from),'unknowns':list(unknowns),'sizes':[{'symbol':k,'value':v} for k,v in sizes],
        'objective':objective,'sense':sense,'constraints':list(constraints),'choice_variables':list(choice_variables),'multipliers':list(multipliers),'solution':list(solution),
        'expression':expression,'scaled':list(scaled),'degree':degree,'note':note}


def step(id,type,title,premises,results=(),checks=(),section='3',paper_equation='',origin='ai_supplement',operation='',explanation='',result_latex='',uncheckable_reason='',**detail):
    unknown=set(detail)-set(DETAIL)
    if unknown:raise KeyError(unknown)
    return {'id':id,'section':section,'type':type,'title':title,'premises':list(premises),'paper_equation':paper_equation,'origin':origin,
        'evidence':copy.deepcopy(REF) if origin=='paper_explicit' else [],'operation':operation,'explanation':explanation,'intermediate_latex':[],
        'result_latex':result_latex or title,'results':list(results),'checks':list(checks),'uncheckable_reason':uncheckable_reason,'detail':{**copy.deepcopy(DETAIL),**detail}}


def sym(name,meaning,role='endogenous',domain='positive',indices=(),range='',latex=None,section='3'):
    return {'name':name,'latex':latex or name,'meaning':meaning,'role':role,'domain':domain,'indices':list(indices),'range':range,'section':section,'note':''}


def assumption(id,category,statement,formulas=(),origin='paper_explicit'):
    return {'id':id,'category':category,'statement':statement,'latex':'','formulas':list(formulas),'origin':origin,'evidence':copy.deepcopy(REF) if origin=='paper_explicit' else []}


def lemmas():
    return json.loads(SEED.read_text(encoding='utf-8'))


def lemma_lookup(lemma_id,revision):
    """Pure-test lookup: seed lemmas count as approved at revision 1."""
    doc=lemmas().get(lemma_id)
    return doc if doc is not None and revision==1 else None


SYMBOLS=[
    sym('n','destination region','index','positive_integer',range='N'),sym('i','source region','index','positive_integer',range='N'),
    sym('k','summation region','index','positive_integer',range='N'),sym('j','variety','index','positive_integer',range='J'),
    sym('m','summation variety','index','positive_integer',range='J'),sym('N','number of regions','size','positive_integer'),
    sym('J','number of varieties (lemma instance)','size','positive_integer'),sym('z','variety mass integration variable','variable','nonnegative'),
    sym('alpha','goods expenditure share','parameter','unit_interval',latex='\\alpha'),sym('sigma','elasticity of substitution','parameter','gt_one',latex='\\sigma'),
    sym('F','fixed labor cost','parameter'),
    sym('U','direct utility','endogenous',indices=['n'],latex='U_n'),sym('V','indirect utility','definition',indices=['n'],latex='V_n'),
    sym('C','goods consumption index','endogenous',indices=['n'],latex='C_n'),sym('h','residential land use','endogenous',indices=['n'],latex='h_n'),
    sym('v','per-capita income','endogenous',indices=['n'],latex='v_n'),sym('P','goods price index','endogenous',indices=['n'],latex='P_n'),
    sym('r','land rent','endogenous',indices=['n'],latex='r_n'),sym('mu','budget multiplier','multiplier',indices=['n'],latex='\\mu_n'),
    sym('w','wage','endogenous',indices=['n'],latex='w_n'),sym('L','population','endogenous',indices=['n'],latex='L_n'),
    sym('A','productivity','exogenous',indices=['n'],latex='A_n'),sym('H','land supply','exogenous',indices=['n'],latex='H_n'),
    sym('d','iceberg trade cost','exogenous',indices=['n','i'],latex='d_{ni}'),sym('B','demand shifter facing a firm','exogenous',indices=['i'],latex='B_i'),
    sym('p0','mill price','endogenous',indices=['i'],latex='p_i'),sym('p','delivered price','definition',indices=['n','i'],latex='p_{ni}'),
    sym('x','firm output','endogenous',indices=['i'],latex='x_i'),sym('M','number of varieties','endogenous',indices=['i'],latex='M_i'),
    sym('pi','expenditure share','definition',indices=['n','i'],latex='\\pi_{ni}'),
    sym('pv','variety price','exogenous',indices=['j'],latex='p(j)'),sym('cv','variety quantity','endogenous',indices=['j'],latex='c(j)'),
    sym('Cq','target composite quantity','exogenous',latex='C'),sym('PJ','CES price index over J varieties','definition',latex='P^J'),
    sym('lam','cost-minimisation multiplier','multiplier',latex='\\lambda'),
]

ASSUMPTIONS=[
    assumption('A1','preferences','Cobb-Douglas over goods and land; CES over varieties'),
    assumption('A2','technology','Labor l = F + x/A per variety'),
    assumption('A3','markets','Iceberg costs with no cost within a region',[eq('d[n,n]','1')]),
    assumption('A4','markets','Monopolistic competition with free entry'),
    assumption('A5','agents','Land rents are redistributed to local residents'),
    assumption('A6','mobility','Labor is perfectly mobile within each country'),
]

V14=('(1/alpha)*(sigma/(sigma-1))**(-alpha)*((1-alpha)/alpha)**(alpha-1)*(sigma*F)**(-alpha/(sigma-1))'
     '*A[n]**alpha*H[n]**(1-alpha)*pi[n,n]**(-alpha/(sigma-1))*L[n]**(-(sigma*(1-alpha)-1)/(sigma-1))')
P8='sigma/(sigma-1)*(1/(sigma*F))**(1/(1-sigma))*Sum(L[i]*(d[n,i]*w[i]/A[i])**(1-sigma),(i,1,N))**(1/(1-sigma))'
PI9='L[i]*(d[n,i]*w[i]/A[i])**(1-sigma)/Sum(L[k]*(d[n,k]*w[k]/A[k])**(1-sigma),(k,1,N))'
CD_OBJ='alpha*log(C[n]/alpha)+(1-alpha)*log(h[n]/(1-alpha))'


def qse_chain():
    steps=[
        step('s01','definition','Upper-tier utility',['A1'],[eq('U[n]','(C[n]/alpha)**alpha*(h[n]/(1-alpha))**(1-alpha)')],paper_equation='(1)',origin='paper_explicit',defines=['U']),
        step('s02','optimization','Goods and land demand',['A1','s01'],[eq('C[n]','alpha*v[n]/P[n]'),eq('h[n]','(1-alpha)*v[n]/r[n]')],
            [check('optimization',objective=CD_OBJ,sense='max',constraints=['P[n]*C[n]+r[n]*h[n]-v[n]'],choice_variables=['C[n]','h[n]'],multipliers=['mu[n]'],
                solution=[eq('C[n]','alpha*v[n]/P[n]'),eq('h[n]','(1-alpha)*v[n]/r[n]'),eq('mu[n]','1/v[n]')])],
            objective_latex='\\max \\alpha\\ln(C_n/\\alpha)+(1-\\alpha)\\ln(h_n/(1-\\alpha))',choice_variables=['C[n]','h[n]'],constraints_latex=['P_nC_n+r_nh_n=v_n'],
            lagrangian_latex='\\mathcal L=\\alpha\\ln\\frac{C_n}{\\alpha}+(1-\\alpha)\\ln\\frac{h_n}{1-\\alpha}-\\mu_n(P_nC_n+r_nh_n-v_n)',
            focs_latex=['\\alpha/C_n=\\mu_nP_n','(1-\\alpha)/h_n=\\mu_nr_n'],multiplier_elimination_latex=['P_nC_n+r_nh_n=1/\\mu_n=v_n'],solution_latex='P_nC_n=\\alpha v_n,\\ r_nh_n=(1-\\alpha)v_n'),
        step('s03','definition','Indirect utility is utility at the optimum',['s01','s02'],[eq('V[n]','(C[n]/alpha)**alpha*(h[n]/(1-alpha))**(1-alpha)')],defines=['V']),
        step('s04','algebra','Indirect utility',['s02','s03'],[eq('V[n]','v[n]/(P[n]**alpha*r[n]**(1-alpha))')],[check('identity',uses=['s03','s02'])],
            paper_equation='(2)',origin='paper_explicit',operation='substitute optimal demands into utility'),
        step('s05','definition','CES price index over J varieties',['A1'],[eq('PJ','Sum(pv[m]**(1-sigma),(m,1,J))**(1/(1-sigma))')],defines=['PJ']),
        step('s06','lemma_instance','CES demand for J varieties',['A1','s05'],[eq('cv[j]','(pv[j]/PJ)**(-sigma)*Cq')],
            [check('optimization',uses=['s05'],sizes=[('J',3)],objective='Sum(pv[m]*cv[m],(m,1,J))',sense='min',constraints=['Sum(cv[m]**((sigma-1)/sigma),(m,1,J))**(sigma/(sigma-1))-Cq'],
                choice_variables=['cv[j]'],multipliers=['lam'],solution=[eq('cv[j]','(pv[j]/PJ)**(-sigma)*Cq'),eq('lam','PJ')])],
            paper_equation='(3)',origin='paper_explicit',lemma_id='ces_two_good',lemma_revision=1,generalization='Two goods generalised to J discrete varieties; same Lagrangian, one FOC per variety'),
        step('s07','algebra','Minimum expenditure equals P times C',['s05','s06'],[eq('Sum(pv[m]*cv[m],(m,1,J))','PJ*Cq')],[check('identity',uses=['s06','s05'],sizes=[('J',3)])],operation='sum spending over varieties'),
        step('s08','optimization','Markup pricing',['A2','A4'],[eq('p0[i]','sigma/(sigma-1)*w[i]/A[i]')],
            [check('optimization',objective='(p0[i]-w[i]/A[i])*B[i]*p0[i]**(-sigma)',sense='max',choice_variables=['p0[i]'],solution=[eq('p0[i]','sigma/(sigma-1)*w[i]/A[i]')])],
            paper_equation='(4)',origin='paper_explicit',objective_latex='\\max_{p_i}(p_i-w_i/A_i)B_ip_i^{-\\sigma}',choice_variables=['p0[i]'],constraints_latex=['none'],
            lagrangian_latex='\\pi(p_i)=(p_i-w_i/A_i)B_ip_i^{-\\sigma}',focs_latex=['B_ip_i^{-\\sigma}-\\sigma(p_i-w_i/A_i)B_ip_i^{-\\sigma-1}=0'],solution_latex='p_i=\\frac{\\sigma}{\\sigma-1}\\frac{w_i}{A_i}'),
        step('s09','definition','Delivered price',['A3'],[eq('p[n,i]','d[n,i]*p0[i]')],defines=['p']),
        step('s10','definition','Free entry: operating profit covers fixed cost',['A4'],[eq('(p0[i]-w[i]/A[i])*x[i]','w[i]*F')],origin='paper_explicit'),
        step('s11','algebra','Firm output',['s08','s10'],[eq('x[i]','(sigma-1)*A[i]*F')],[check('solve',uses=['s08'],solve_from=['s10'],unknowns=['x[i]'])],paper_equation='(5)',origin='paper_explicit',operation='substitute markup into zero profit'),
        step('s12','definition','Labor market clearing',['A2'],[eq('L[i]','M[i]*(F+x[i]/A[i])')],origin='paper_implicit'),
        step('s13','algebra','Number of varieties',['s11','s12'],[eq('M[i]','L[i]/(sigma*F)')],[check('solve',uses=['s11'],solve_from=['s12'],unknowns=['M[i]'])],paper_equation='(6)',origin='paper_explicit',operation='solve labor clearing'),
        step('s14','definition','Price index over a continuum of varieties',['A1'],[eq('P[n]','Sum(Integral(p[n,i]**(1-sigma),(z,0,M[i])),(i,1,N))**(1/(1-sigma))')],defines=['P']),
        step('s15','algebra','Price index',['s08','s09','s13','s14'],[eq('P[n]',P8)],[check('identity',uses=['s14','s09','s08','s13'])],paper_equation='(8)',origin='paper_explicit',operation='integrate symmetric varieties and substitute (4),(6)'),
        step('s16','definition','Expenditure share',['A1','s14'],[eq('pi[n,i]','Integral(p[n,i]**(1-sigma),(z,0,M[i]))/P[n]**(1-sigma)')],defines=['pi']),
        step('s17','algebra','Trade share',['s08','s09','s13','s15','s16'],[eq('pi[n,i]',PI9)],
            [check('identity',uses=['s16','s15','s09','s08','s13']),check('homogeneity',result_index=-1,expression=PI9,scaled=['w'],degree='0')],
            paper_equation='(9)',origin='paper_explicit',operation='substitute (8) into the expenditure share'),
        step('s18','algebra','Shares sum to one',['s17'],[eq('Sum(pi[n,i],(i,1,N))','1')],[check('identity',uses=['s17'])],operation='sum over sources'),
        step('s19','algebra','Price index from own trade share',['A3','s15','s17'],[eq('P[n]','sigma/(sigma-1)*(L[n]/(sigma*F*pi[n,n]))**(1/(1-sigma))*w[n]/A[n]')],
            [check('identity',uses=['s15','s17','A3'])],paper_equation='(10)',origin='paper_explicit',operation='invert (9) at i=n'),
        step('s20','definition','Income and land market',['A5'],[eq('v[n]*L[n]','w[n]*L[n]+r[n]*H[n]'),eq('r[n]*H[n]','(1-alpha)*v[n]*L[n]')],origin='paper_explicit'),
        step('s21','algebra','Income',['s20'],[eq('v[n]','w[n]/alpha')],[check('solve',solve_from=['s20'],unknowns=['v[n]','r[n]'])],paper_equation='(11)',origin='paper_explicit',operation='solve income and land clearing'),
        step('s22','algebra','Land rent',['s20'],[eq('r[n]','(1-alpha)/alpha*w[n]*L[n]/H[n]')],[check('solve',solve_from=['s20'],unknowns=['v[n]','r[n]'])],paper_equation='(12)',origin='paper_explicit',operation='solve income and land clearing'),
        step('s23','equilibrium','Goods market clearing',['A4','s17'],[eq('w[i]*L[i]','Sum(pi[n,i]*w[n]*L[n],(n,1,N))')],paper_equation='(13)',origin='paper_explicit',
            unknowns=['w[n]','L[n]'],equations=['s17'],numeraire='\\sum_n w_nL_n=1',existence_conditions_latex=['\\sigma(1-\\alpha)>1']),
        step('s24','algebra','Indirect utility in terms of own trade share and population',['s04','s19','s21','s22'],[eq('V[n]',V14)],[check('identity',uses=['s04','s19','s21','s22'])],
            paper_equation='(14)',origin='paper_explicit',operation='substitute (10)-(12) into (2)'),
        step('s25','algorithm','Fixed-point iteration',['s23','s24'],why_numeric='Trade shares depend on all wages and populations',iteration_latex=['w^{t+1}=w^t(\\text{sales}/w^tL^t)^{1/4}'],damping='0.25',stopping_rule='max relative goods-market error < 1e-8'),
    ]
    labels=['(1)','(2)','(3)','(4)','(5)','(6)','(8)','(9)','(10)','(11)','(12)','(13)','(14)']
    return {'scope':{'sections':['3'],'notes':''},
        'paper_equations':[{'label':l,'section':'3','latex':'','in_scope':True,'evidence':copy.deepcopy(REF)} for l in labels],
        'symbols':copy.deepcopy(SYMBOLS),'assumptions':copy.deepcopy(ASSUMPTIONS),'steps':steps,'notes':''}


def find(doc,step_id):return next(s for s in doc['steps'] if s['id']==step_id)
