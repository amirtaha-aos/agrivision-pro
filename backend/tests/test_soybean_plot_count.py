import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cv2
from fastapi import UploadFile
import numpy as np
import torch

from operations_api import inspect
from train_soybean_plot_count import TILES, capture_quality, estimate_seedling_plot, predict_plot_counts


class SoybeanPlotCountTests(unittest.IsolatedAsyncioTestCase):
    async def test_inspection_requires_recapture_on_blank_images(self):
        with TemporaryDirectory() as directory:
            model_root = Path(directory)
            (model_root / 'soybean_count.pt').touch()
            with patch('train_soybean_plot_count.MODEL_ROOT', model_root), patch(
                'train_soybean_plot_count.load_count_model'
            ) as load_model:
                cases = [(0, 'underexposed'), (127, 'blur_or_low_texture'), (255, 'clipped_highlights')]
                for value, issue in cases:
                    with self.subTest(value=value):
                        frame = np.full((384, 512, 3), value, dtype=np.uint8)
                        _, encoded = cv2.imencode('.png', frame)
                        upload = UploadFile(BytesIO(encoded.tobytes()), filename='blank.png')
                        result = await inspect(upload, crop='soybean', view='seedling_plot')
                        count = result['seedling_plot_count']
                        self.assertEqual(count['status'], 'recapture_required')
                        self.assertIn(issue, count['quality']['issues'])
                        self.assertNotIn('seedlings', count)
                load_model.assert_not_called()

    def test_count_rejects_sharp_frames_outside_its_exposure_range(self):
        with TemporaryDirectory() as directory:
            model_root = Path(directory)
            (model_root / 'soybean_count.pt').touch()
            grid = np.indices((384, 512)).sum(axis=0) % 2
            with patch('train_soybean_plot_count.MODEL_ROOT', model_root), patch(
                'train_soybean_plot_count.load_count_model'
            ) as load_model:
                for minimum, maximum in ((45, 78), (144, 195)):
                    with self.subTest(minimum=minimum, maximum=maximum):
                        gray = np.where(grid, maximum, minimum).astype(np.uint8)
                        frame = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
                        self.assertEqual(capture_quality(frame)['issues'], [])
                        count = estimate_seedling_plot(frame)
                        self.assertEqual(count['status'], 'recapture_required')
                        self.assertIn('outside_count_exposure_range', count['quality']['issues'])
                        self.assertNotIn('seedlings', count)
                load_model.assert_not_called()

    def test_flip_average_keeps_counts_in_their_own_plot(self):
        tile = torch.tensor([[1., 3.], [5., 7.]]).reshape(1, 1, 2, 2)
        first = tile.expand(TILES * TILES, -1, -1, -1)
        second = first * 2
        tiles = torch.cat((first, second))

        def model(batch):
            return batch[:, 0, 0, 0].unsqueeze(1)

        expected = torch.tensor([4., 8.]) * TILES * TILES
        torch.testing.assert_close(predict_plot_counts(model, tiles), expected)
        torch.testing.assert_close(predict_plot_counts(model, tiles.flip((-1, -2))), expected)


if __name__ == '__main__':
    unittest.main()
