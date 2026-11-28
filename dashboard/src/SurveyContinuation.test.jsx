import {fireEvent, render, screen, within} from '@testing-library/react';
import SurveyContinuation from './SurveyContinuation';

jest.mock('./SurveyMap', () => ({allowReplay}) =>
  <div aria-label="Route map">{allowReplay ? 'With replay' : 'Plan preview'}</div>);

const points = [
  {action:'transit'}, {action:'scan_start'}, {action:'scan_end'},
  {action:'scan_start'}, {action:'scan_end'}, {action:'transit'},
];
const sortie = {number:1, points, flight_seconds:127, distance_m:200,
  battery_on_landing_percent:36, swap_after:false};
const plan = {inputs:{endurance_min:4}, sorties:[sortie]};

test('previews confirmed progress and only exports after the remaining route is reviewed', async () => {
  const api = jest.fn().mockResolvedValue({
    json: async () => ({...plan, total_minutes:2.1}),
  });
  const download = jest.fn();
  render(<SurveyContinuation plan={plan} api={api} download={download} fa={false} />);
  const preview = screen.getByRole('button', {name:'Preview remaining survey'});
  const progress = screen.getByLabelText('Completed scan sections in this sortie');
  const landed = screen.getByLabelText(/I confirmed the aircraft landed/);
  const checkpoint = {survey:plan.inputs, sortie_number:1, completed_sections:1};

  expect(preview).toBeDisabled();
  fireEvent.change(progress, {target:{value:'1'}});
  expect(preview).toBeDisabled();
  fireEvent.click(landed);
  fireEvent.change(progress, {target:{value:'3'}});
  expect(preview).toBeDisabled();
  fireEvent.change(progress, {target:{value:'1'}});
  fireEvent.click(preview);

  const planFile = await screen.findByRole('button', {name:'QGroundControl .plan'});
  expect(api).toHaveBeenCalledWith('resume', checkpoint);
  expect(screen.getByLabelText('Route map')).toHaveTextContent('Plan preview');
  expect(planFile).toBeDisabled();
  fireEvent.click(screen.getByLabelText(/I reviewed the remaining route/));
  fireEvent.click(planFile);
  expect(download).toHaveBeenCalledWith(1, 'plan', checkpoint);

  fireEvent.change(progress, {target:{value:'2'}});
  const section = screen.getByRole('group', {name:'Resume after a battery swap'});
  expect(within(section).queryByRole('button', {name:'QGroundControl .plan'})).not.toBeInTheDocument();
});

test('shows completion with no files when there is no remaining survey', async () => {
  const api = jest.fn().mockResolvedValue({json:async () => ({sorties:[]})});
  render(<SurveyContinuation plan={plan} api={api} download={jest.fn()} fa={false} />);
  fireEvent.change(screen.getByLabelText('Completed scan sections in this sortie'), {target:{value:'2'}});
  fireEvent.click(screen.getByLabelText(/I confirmed the aircraft landed/));
  fireEvent.click(screen.getByRole('button', {name:'Preview remaining survey'}));
  expect(await screen.findByRole('status')).toHaveTextContent('All survey sections are marked complete');
  expect(screen.queryByRole('button', {name:'QGroundControl .plan'})).not.toBeInTheDocument();
});
