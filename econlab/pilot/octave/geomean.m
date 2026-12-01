function g = geomean(x)
  % Geometric mean (MATLAB Statistics Toolbox function; Octave core lacks it).
  g = exp(mean(log(x)));
end
