import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import MonitoringHistory from './MonitoringHistory';

const reportFile = (name, data) => {
  const file = new File([JSON.stringify(data)], name, { type: 'application/json' });
  file.text = async () => JSON.stringify(data);
  return file;
};

afterEach(() => { delete global.fetch; });

test('merges imported reports without sending embedded image previews', async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({
    status: 'observations_merged', unique_image_views: 1, duplicate_image_views_removed: 1, groups: [],
  }) });
  render(<MonitoringHistory darkMode={false} language="en" />);
  fireEvent.click(screen.getByText('Multi-drone reports & repeat visits'));
  const data = { version: '1.1', context: { field_id: 'TEST' }, frames: [{ frame_index: 0 }], preview: 'large-image' };
  fireEvent.change(screen.getByLabelText('Monitoring reports (2–20 JSON files)'), {
    target: { files: [reportFile('first.json', data), reportFile('second.json', data)] },
  });
  const button = screen.getByRole('button', { name: 'Merge reports' });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  expect(await screen.findByText('Observations merged')).toBeInTheDocument();
  const [url, options] = global.fetch.mock.calls[0];
  expect(url).toContain('/api/monitoring/merge');
  const sent = JSON.parse(options.body);
  expect(sent.reports).toHaveLength(2);
  expect(sent.reports[0]).not.toHaveProperty('preview');
});

test('planning-only reports cannot be submitted as image observations', async () => {
  global.fetch = jest.fn();
  render(<MonitoringHistory darkMode={false} language="en" />);
  fireEvent.click(screen.getByText('Multi-drone reports & repeat visits'));
  fireEvent.change(screen.getByLabelText('Earlier report'), { target: { files: [reportFile('plan.json', {
    version: '1.1', context: {}, frames: [],
  })] } });
  expect(await screen.findByRole('alert')).toHaveTextContent('with analyzed frames');
  expect(screen.getByRole('button', { name: 'Compare visits' })).toBeDisabled();
  expect(screen.getByRole('checkbox')).not.toBeChecked();
  expect(global.fetch).not.toHaveBeenCalled();
});
