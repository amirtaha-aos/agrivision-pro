# AgriVision Pro

AgriVision Pro brings agricultural drone survey planning, MAVLink telemetry, and RGB crop inspection into one local dashboard. The React frontend runs alongside separate FastAPI services for flight operations and image processing.

[![AgriVision Pro demo showing apple inspection and a QGroundControl survey route](docs/demo-cover.jpg)](https://github.com/amirtaha-aos/agrivision-pro/releases/download/v2026.11.28/AgriVision-Pro-LinkedIn-Demo.mp4)

## Demo videos

| Video | What it shows |
| --- | --- |
| [Full walkthrough](https://github.com/amirtaha-aos/agrivision-pro/releases/download/v2026.11.28/AgriVision-Pro-LinkedIn-Demo.mp4) | Crop inspection, mission planning, and the PX4 simulation |
| [Crop inspection](https://github.com/amirtaha-aos/agrivision-pro/releases/download/v2026.11.28/01-Crop-Inspection.mp4) | Apple tracking, soybean RGB inspection, and an orchard scouting map |
| [Mission planning](https://github.com/amirtaha-aos/agrivision-pro/releases/download/v2026.11.28/02-Mission-Planning.mp4) | Coverage planning for a published farm boundary, battery sorties, and QGroundControl export |
| [PX4 SITL tests](https://github.com/amirtaha-aos/agrivision-pro/releases/download/v2026.11.28/03-PX4-SITL-Tests.mp4) | Mission upload, telemetry recovery, battery-triggered return, and resumed coverage in simulation |

## Dashboard

[Open AgriVision Pro](https://agrivision-pro.pages.dev/) with Google, a password or a registered passkey. The hosted dashboard uses the [field station](deploy/cloudflare/README.md) for live video, telemetry and analysis. On the provisioned Mac, start the services and the outbound connection with `python3.11 start.py --cloud`. Aircraft commands and hardware configuration stay local.

- **Live Globe** shows satellite imagery, mission boundaries and drone telemetry. View 12 hours of wind, gusts and precipitation, with forecast playback and details for a searched location, a map point, the device location or the mission area. The weather request uses a regional grid and the dashboard interpolates the selected-point forecast locally. [Open-Meteo forecast documentation](https://open-meteo.com/en/docs)
- **Farm Scanner** builds survey routes from field boundaries, estimates battery-constrained sorties and exports QGroundControl plans and coordinate CSV files. An operator can regenerate the remaining route after a battery change.
- **Live Inspection** reads RGB sample footage, uploaded video frames or the connected camera. It provides apple fruit tracking, soybean canopy and seedling inspection, and frame-quality feedback.
- **Crop Health** reviews image and video observations and supports georeferenced scouting output when valid location metadata is available.
- **Drone Control** shows the connection profile, flight telemetry, camera controls, and mission sessions. The recordings document simulator behavior. Field use requires independent checks of the aircraft, operating area and plan.

RGB cues and visible track counts are scouting observations. Field disease confirmation and harvest estimates require ground reference data and calibration.

## Run locally

Use Python 3.11, Node.js 22 or 24, and npm. FFmpeg is needed for downloading and preparing the stock-video samples.

```bash
git clone https://github.com/amirtaha-aos/agrivision-pro.git
cd agrivision-pro

python3.11 -m venv backend/venv311
backend/venv311/bin/python -m pip install -r backend/requirements.txt
npm ci --prefix dashboard
python3.11 start.py --install-models
```

On an Apple Silicon Mac, use a native arm64 Python 3.11 when creating the virtual environment. Check with `python3.11 -c "import platform; print(platform.machine())"`. With Homebrew the native interpreter is usually `/opt/homebrew/bin/python3.11`.

For a second checkout on the same machine, `python3.11 start.py --port-offset 100 --no-browser` starts its dashboard on port 3100 and its APIs on 8100 and 8101. The launcher configures the frontend for that set of ports.

On macOS and Linux, the launcher starts all three services and stops them with Ctrl+C.

| Service | Local URL |
| --- | --- |
| Dashboard | [localhost:3000](http://localhost:3000/) |
| Live Globe | [localhost:3000/?view=map](http://localhost:3000/?view=map) |
| Live Inspection | [localhost:3000/?view=live](http://localhost:3000/?view=live) |
| MAVLink and mission API | [127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) |
| Image processing API | [127.0.0.1:8001/docs](http://127.0.0.1:8001/docs) |

### Models and video samples

The first run above downloads the [model and evaluation bundle](https://github.com/amirtaha-aos/agrivision-pro/releases/download/v2026.11.28/AgriVision-Pro-Models.tar.gz), checks its SHA-256 digest and adds missing files. Existing local training results are preserved. For normal starts, run `python3.11 start.py` without the flag. This also starts the dashboard offline without the custom weights. Install the models separately or add optional field footage with these commands.

```bash
backend/venv311/bin/python backend/install_models.py
backend/venv311/bin/python backend/fetch_real_videos.py
```

In **Live Inspection**, choose **AgriVision v2 · motion tracking** for apples or the soybean seedling view for overhead seedling imagery. The stock-video installer populates three attributed RGB videos. The checkout also includes one labeled soybean seedling image. Other rows require their original sample assets. See [sample setup and evaluation](REAL_VIDEO_TESTS.md).

### Tests

With the dashboard running, check all three services in a second terminal. The command reads telemetry, processes the bundled soybean image and exercises planning, resume, QGroundControl and CSV exports for the published parcels. It does not open a camera, connect to a controller or send flight commands. Without the optional weights it checks the foliage method and prints a warning. Use the same `--port-offset` as the launcher.

```bash
backend/venv311/bin/python backend/check_running.py
```

To run the test suites and compile the client and authentication gateway locally:

```bash
(cd backend && MPLBACKEND=Agg venv311/bin/python -m unittest discover -s tests)
CI=true npm test --prefix dashboard -- --watchAll=false --runInBand
REACT_APP_SAME_ORIGIN=1 GENERATE_SOURCEMAP=false npm run build --prefix dashboard
npm ci --prefix deploy/cloudflare
npm test --prefix deploy/cloudflare
npm run build --prefix deploy/cloudflare
npm run check --prefix deploy/cloudflare
```

### Live inspection and performance checks

The live view selects the v2 orchard detector when its weights are installed. The previous detector remains available for comparisons. The browser requests one frame at a time and sends `transport: "jpeg-v1"`. Each reply carries a four-byte big-endian metadata length, JSON metadata and the JPEG. Existing JSON clients continue to receive inline base64 frames. Camera previews can share a processed frame for 50 ms. Operator snapshots always acquire a new frame.

Run the following checks after installing the corresponding media, annotation sidecars and weights. The soybean test uses the included overhead image. The apple tests require the matching APPLE MOTS clips and labels. The evaluator verifies the media digest, counts skipped frames, and only reports F1 when reference boxes exist.

```bash
cd backend
OMP_NUM_THREADS=3 venv311/bin/python benchmark_live_inspection.py --sample soybean-seedling-plot
OMP_NUM_THREADS=3 venv311/bin/python benchmark_live_inspection.py --sample apple-mots-tracking --sample apple-mots-uav
OMP_NUM_THREADS=3 venv311/bin/python benchmark_live_inspection.py --detail --sample apple-mots-tracking --sample apple-mots-uav
```

[Measured runtime and count results](docs/runtime-checks.md) · [Authenticated gateway setup](deploy/cloudflare/README.md)

## Sources and credits

- Okanagan apple footage by Everett Bumstead and soybean footage by suellen baker. The demo adds dashboard overlays and editing. [Apple footage](https://www.pexels.com/video/apple-orchard-by-drone-19666848/) · [Soybean footage](https://www.pexels.com/video/soybean-crops-in-the-farmland-6622665/) · [Pexels license](https://www.pexels.com/license/)
- Québec orchard imagery by Liuyi He, adapted as a scouting contour. [Dataset](https://data.mendeley.com/datasets/np3b29z5z2/1) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- The Gaspé experiment uses published Québec agricultural parcels. Satellite imagery in the application is attributed on the map. [La Financière agricole du Québec / BDPPAD](https://open.canada.ca/data/en/dataset/1995c916-81e5-4eed-9142-c3763423dfc8) · [Esri World Imagery](https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9)
- Training sources include Apple MOTS for fruit tracking, V-MTL-PlotCounter for soybean seedlings, and AppleLeaf9 and SoyaHealthVision for the field-research classifier. [Apple MOTS](https://zenodo.org/records/5939726) · [V-MTL-PlotCounter](https://github.com/2xuexiao/V-MTL-PlotCounter-Agent) · [AppleLeaf9](https://github.com/JasonYangCode/AppleLeaf9) · [SoyaHealthVision](https://data.mendeley.com/datasets/hkbgh5s3b7/1)
