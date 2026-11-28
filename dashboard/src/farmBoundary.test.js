import {matchesBoundary, parseBoundary} from './farmBoundary';

test('farm A report cannot be displayed on farm B after boundary change', () => {
  const farmA = parseBoundary('51,-75\n51.01,-75\n51.01,-74.99');
  const farmB = parseBoundary('52,-75\n52.01,-75\n52.01,-74.99');
  expect(matchesBoundary({boundary:farmA}, farmA)).toBe(true);
  expect(matchesBoundary({boundary:farmA}, farmB)).toBe(false);
  expect(matchesBoundary({contour:{}}, farmA)).toBe(false);
});
