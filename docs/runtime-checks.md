# AgriVision runtime checks

Measurements on the same Apple Silicon laptop with Python 3.11, Torch 2.16.0, OpenCV 4.8.1 and OMP_NUM_THREADS=3. CPU load and decoder versions affect the timing and detector output. The comparison used the same weights and input frames on both paths.

## Live inspection

The baseline is Git revision `3a2cb72`. Old and new code ran alternately on each selected frame. The first two pairs warmed the model and decoder. Each video contributed 20 timed pairs. The still image was repeated eight times for timing only. Rendering includes the quality check, inference, tracking and message encoding. Sizes are application payloads before WebSocket compression. Image bytes, boxes, object IDs, quality and counts matched on each pair.

| Input | Previous median ms | Updated median ms | Previous mean bytes | Updated mean bytes |
| --- | ---: | ---: | ---: | ---: |
| APPLE MOTS tracking | 108.89 | 89.51 | 290137 | 222838 |
| APPLE MOTS UAV | 110.36 | 86.26 | 241378 | 181888 |
| Soybean growing field, leaf regions | 43.86 | 30.62 | 224270 | 168359 |
| Soybean seedling plot, still | 84.89 | 70.61 | 151111 | 120898 |

## Count checks

The full annotated clips were rendered once per mode. F1 uses one-to-one matching at IoU ≥ 0.5. MAE is the mean absolute difference between visible and reference counts per evaluated frame. The second apple clip provides counts and identities only. No frames were rejected by the quality gate in these runs.

| Sample | Mode | Frames | MAE | F1 | Confirmed tracks / reference IDs |
| --- | --- | ---: | ---: | ---: | ---: |
| APPLE MOTS 0001 | Fast | 84 | 5.42 | 70.11% | 175 / 161 |
| APPLE MOTS 0001 | Detailed | 84 | 5.00 | 72.37% | 167 / 161 |
| APPLE MOTS 0008 | Fast | 66 | 6.24 | Unavailable | 50 / 64 |
| APPLE MOTS 0008 | Detailed | 66 | 7.41 | Unavailable | 46 / 64 |
| Soybean plot 39 | Overhead | 1 | 5 | 92.18% | Still image, 119 detections / 124 labels |

These are playback checks on the bundled examples. They cannot establish accuracy on new farms, diagnose disease or guarantee unique counts over repeated passes. Reference labels cover the annotated foreground. Changing the detector threshold to fit these clips would compromise their value for regression testing.

## Planning and the dashboard

The gzip size of the initial production JavaScript bundle fell from 188.54 kB to 110.82 kB. Drone Control, Crop Health, Live Globe and Live Inspection load additional chunks when opened. This comparison measures the initial script, not total traffic after visiting all tabs.

The original and updated contour outputs matched on a computational benchmark with 10,000 test observations, a 400 m square and a 5 m grid. Median runtime over three runs went from 996 ms to 418 ms. This fixture is isolated from dashboard data. A concave six-vertex planning fixture preserved the route and battery schedule. The plan cache uses validated survey inputs and excludes aircraft state and battery readings.

Local HTTP checks covered the four published Québec parcels, QGroundControl plan and CSV exports, and a resume after one completed pass. Remaining geometries matched within a millimetre including split passes. The checks did not fly an aircraft or import plans in QGroundControl.
