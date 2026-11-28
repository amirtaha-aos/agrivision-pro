import { fireEvent, render, screen } from '@testing-library/react';
import RealVideoSamples from './RealVideoSamples';

afterEach(() => { delete global.fetch; });

test('plays local sample and analyzes the selected video without inventing crop evidence', async () => {
  const sample = { id: 'orchard', title: 'Real orchard', title_fa: 'باغ واقعی', author: 'Creator',
    country: 'CA', duration_seconds: 28, width: 1920, height: 1080, bytes: 1000000,
    source_url: 'https://www.pexels.com/video/example/', license_url: 'https://www.pexels.com/license/',
    media_url: '/api/monitoring/samples/orchard/video', poster_url: '/api/monitoring/samples/orchard/poster', available: true };
  global.fetch = jest.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ samples: [sample] }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({
      summary: { accepted_frames: 40, sampled_frames: 48, rejected_frames: 8, rgb_metrics: {} },
      frames: [], previews: [], source: { failed_indices: [] },
      test_evidence: { elapsed_seconds: 2.5, tested_at: '2026-11-12T10:00:00Z', current_code: true },
    }) });
  render(<RealVideoSamples language="en" />);
  const button = await screen.findByRole('button', { name: 'Analyze this video' });
  expect(screen.getByLabelText('Real orchard')).toHaveAttribute('controls');
  expect(screen.getByLabelText('Real orchard').getAttribute('src')).toContain('/samples/orchard/video');
  fireEvent.click(button);
  expect(await screen.findByText('Test result: Real orchard')).toBeInTheDocument();
  expect(global.fetch.mock.calls[1][0]).toContain('/samples/orchard/analyze');
  expect(global.fetch.mock.calls[1][1].method).toBe('POST');
  expect(screen.getByText(/Pest diagnosis: unknown/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Download complete test report' })).toBeEnabled();
});

test('reports an analysis failure instead of displaying fabricated results', async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: false, json: async () => ({ detail: 'unavailable' }) });
  render(<RealVideoSamples language="en" />);
  expect(await screen.findByRole('alert')).toHaveTextContent('library unavailable');
  expect(screen.queryByRole('button', { name: 'Download complete test report' })).not.toBeInTheDocument();
});
