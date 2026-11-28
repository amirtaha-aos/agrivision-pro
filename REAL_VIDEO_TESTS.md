# RGB sample videos and evaluation

Start the local stack from the [project README](README.md). In **Crop Health**, open the real video sample panel for playback and batch analysis. **Live Inspection** streams selected sample frames through the image service and shows the available tracking, counting, and image-quality feedback.

## Install sample media

Run the following from the repository root with FFmpeg and FFprobe installed.

```bash
backend/venv311/bin/python backend/fetch_real_videos.py
```

The installer downloads and processes three stock clips. It retains their original duration, scales them for local playback, and removes audio. The [sample manifest](backend/test_assets/real_videos/manifest.json) records authors, source URLs, licensing, and asset metadata. The labeled benchmark footage has separate source datasets and is documented in the manifest.

| Sample | Source |
| --- | --- |
| Okanagan apple orchard | [Everett Bumstead / Pexels](https://www.pexels.com/video/apple-orchard-by-drone-19666848/) |
| Apple orchard rows from above | [Sascha Weber / Pexels](https://www.pexels.com/video/an-aerial-view-of-an-apple-orchard-28443564/) |
| Growing soybean plants | [suellen baker / Pexels](https://www.pexels.com/video/soybean-crops-in-the-farmland-6622665/) |

Run `backend/venv311/bin/python backend/benchmark_real_videos.py` with the image API running if you want to generate your own local test reports. Real stock footage exercises video decoding, frame sampling, and RGB analysis. Field accuracy requires independent labels, camera calibration, and ground measurements.

## Orchard image fixtures

The backend image tests use attributed Wikimedia Commons photographs. The bundled fixtures may be resized for testing.

- Orchard of apple trees by Philip Halling. [Source](https://commons.wikimedia.org/wiki/File:Orchard_of_apple_trees_-_geograph.org.uk_-_2832057.jpg) · [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/)
- Orchard Trees at Lyveden New Bield by Nigel Stickells. [Source](https://commons.wikimedia.org/wiki/File:Orchard_Trees_at_Lyveden_New_Bield_-_geograph.org.uk_-_324718.jpg) · [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/)
- Pomegranate trees at Skylake Ranch by Frank Schulenburg. [Source](https://commons.wikimedia.org/wiki/File:Pomegranate_trees_at_Skylake_Ranch_(2024)-104A6812.jpg) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)
- Aerial view of a mixed orchard by the USDA. [Source and public domain declaration](https://commons.wikimedia.org/wiki/File:FARMERS_GOV-_Dragon_Fruit_Farmer_Leonardo_Aguila_(20181113-FPAC-LSC-0977).jpg)

## Detailed apple inspection

In Live Inspection select **AgriVision v2 · motion tracking** and **Detailed inspection · slower**. The custom detector processes each tile in its original orientation and as a horizontal mirror, aligns the center and box predictions, and combines them before suppressing duplicates. The default fast mode uses one model pass. Both modes use the same published weights.

The comparison used all 84 frames of the labeled Apple MOTS sequence 0001 clip, source frames 52–135. The clip checksum matched its annotation manifest. Each box could match one foreground annotation at IoU ≥ 0.5. Repeated appearances across frames contribute to the frame metrics. The benchmark compares inference and localization only. [Apple MOTS dataset](https://zenodo.org/records/5939726)

| Orchard v2 inference on the same native arm64 CPU | Matched / predicted boxes | F1 | Mean absolute count error per frame | Median inference time |
| --- | --- | --- | --- | --- |
| Previous implementation (a7ad6eb) | 3,455 / 5,002 | 0.701 | 5.42 | 93 ms |
| Updated fast | 3,456 / 5,002 | 0.701 | 5.42 | 92 ms |
| Updated detailed | 3,513 / 4,851 | 0.724 | 5.00 | 181 ms |

There were 4,857 annotated fruit appearances across the clip. Measurements used Python 3.11, PyTorch 2.15.0, three Torch CPU threads and two OpenCV threads. For a comparison that also scores tracking and applies the live quality gate, add `--detail` to `backend/apple_fruit_video_evaluation.py` with the original sequence, clip and weights.

On the bundled labeled soybean plot, the standard seedling detector returned 119 boxes for 124 annotations, with 112 matches at IoU ≥ 0.5 (F1 0.922) in both versions. This is a single-image regression check. These annotations cover object location and count. Disease diagnosis requires separate labeled pathology data.
