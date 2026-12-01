% Re-run the three equilibria of Redding & Rossi-Hansberg (2017) Sec. 3.9 with the
% author's own solver functions, for a given distance elasticity phi.
% Inputs come from the author's Grid30.mat (productivity draw and graydist distances
% cannot be regenerated identically outside MATLAB). dist there is already ^0.33.
function run_qse(phi, outfile)
  global alpha sigma LL LLwest LLeast F;
  S = load('inputs.mat');
  alpha = S.alpha; sigma = S.sigma; LL = S.LL; LLwest = S.LLwest; LLeast = S.LLeast; F = S.F;
  NN = S.NN; fund = S.fund;
  dist = S.dist .^ (phi / 0.33);          % diagonal stays 1
  printf('phi=%.3f  alpha=%g sigma=%g LL=%g\n', phi, alpha, sigma, LL);

  [w,L,tradesh,dtradesh,converge,t0] = solveHLwCtyOpen_E(fund,dist,S.bord,S.bordcty,NN);
  P = Hpindex(fund,L,w,dtradesh); r = Hlandprice(fund,L,w); realwage = Hrealw(fund,L,w,tradesh);
  printf('baseline: converge=%d  %.0fs\n', converge, t0);

  [cw,cL,ctradesh,cdtradesh,cconverge,t1] = solveHLwCtyOpen_E(fund,dist,S.bord,S.cbordcty,NN);
  cP = Hpindex(fund,cL,cw,cdtradesh); cr = Hlandprice(fund,cL,cw); crealwage = Hrealw(fund,cL,cw,ctradesh);
  welf_c = Hwelfaregains(ctradesh,tradesh,cL,L);
  printf('external liberalization: converge=%d  %.0fs\n', cconverge, t1);

  [ccw,ccL,cctradesh,ccdtradesh,ccconverge,t2] = solveHLwCtyOpen_E(fund,dist,S.cbord,S.bordcty,NN);
  ccP = Hpindex(fund,ccL,ccw,ccdtradesh); ccr = Hlandprice(fund,ccL,ccw); ccrealwage = Hrealw(fund,ccL,ccw,cctradesh);
  welf_cc = Hwelfaregains(cctradesh,tradesh,ccL,L);
  printf('internal liberalization: converge=%d  %.0fs\n', ccconverge, t2);

  Iw = S.Iwest == 1; Ie = S.Ieast == 1;
  printf('WELFARE external: West %.4f%%  East %.4f%%\n', 100*(mean(welf_c(Iw))-1), 100*(mean(welf_c(Ie))-1));
  printf('WELFARE internal: West %.4f%%  East %.4f%%\n', 100*(mean(welf_cc(Iw))-1), 100*(mean(welf_cc(Ie))-1));
  save('-mat7-binary', outfile, 'w','L','P','r','realwage','cw','cL','cP','cr','crealwage', ...
       'ccw','ccL','ccP','ccr','ccrealwage','welf_c','welf_cc','converge','cconverge','ccconverge','phi');
end
