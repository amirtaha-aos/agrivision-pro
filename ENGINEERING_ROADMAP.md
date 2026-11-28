# AgriVision Pro Engineering Roadmap

This project is being upgraded from a compelling prototype into a field-grade engineering system.

The goal state is:

- A drone can fly a mission with explicit hardware or SITL configuration.
- Live captures can be processed during flight.
- Post-flight analysis can continue from the same mission session.
- Every output is traceable to real capture metadata.
- Reports include contour maps, logs, and polished PDF exports.
- The UI is honest about data quality, not silently "filling in" missing reality.

## Current Truth

The repository already has strong raw ingredients:

- MAVLink control endpoints
- React dashboards for flight, crop analysis, and farm scanning
- Multiple image-analysis approaches
- Mission planning and reporting primitives

The main engineering gaps are:

1. Mission state is not yet the central source of truth across live, batch, and report workflows.
2. Hardware-mode vs simulation-mode is not consistently explicit in the UI.
3. Geospatial quality can still degrade sharply if capture metadata is missing.
4. Live frame analysis and post-flight reporting are not yet part of one unified capture pipeline.
5. Detection quality still depends too heavily on generic fallback models.

## Architecture Direction

We will move the product toward five explicit layers:

1. `Flight Layer`
   - MAVLink connection profiles
   - SITL vs hardware vs recorded-log mode
   - safety gates for arm/takeoff/RTL/land

2. `Mission Session Layer`
   - one mission session id per run
   - persistent mission snapshots
   - active mission switching
   - capture manifest and traceability

3. `Capture Layer`
   - image/video frames
   - timestamps
   - GPS, altitude, heading, source camera
   - real georeferenced vs demo-grid quality flags

4. `Analysis Layer`
   - live frame analysis
   - orchard/tree counting
   - disease scoring
   - farm-wide aggregation
   - contour generation and uncertainty reporting

5. `Reporting Layer`
   - JSON session report
   - CSV log export
   - printable PDF
   - later: GeoJSON / orthomosaic / mission replay

## Delivery Plan

### Phase 1: Mission Backbone

Objective:
Create a persistent mission-session model that live capture, post-flight ingestion, reports, and exports can all share.

Acceptance criteria:

- Every planned mission gets a stable session id.
- Sessions can be listed and re-activated.
- Reports and exports run against the active session.
- Session snapshots survive backend restarts.
- Data-quality warnings are explicit in reports.

Status:

- In progress
- Implemented: persistent mission sessions, activation/listing endpoints, real-vs-demo geospatial quality reporting, PDF export

### Phase 2: Honest Flight Control

Objective:
Make the drone-control dashboard explicit about hardware mode, SITL mode, and disconnection state.

Acceptance criteria:

- No silent auto-connect to SITL.
- Hardware connection profile is user-selectable.
- Safety-critical actions are disabled unless preconditions are met.
- Telemetry status is tied to a concrete connection profile.

Planned work:

- remove implicit SITL connect behavior
- add connection profiles and status cards
- expose active flight mode, heartbeat freshness, and arming gates

### Phase 3: Live Geotagged Capture Pipeline

Objective:
Unify live camera operation with mission sessions so the same mission can continue into post-flight reporting.

Acceptance criteria:

- starting a live mission creates or attaches to a mission session
- each stored frame has timestamp + position + source metadata
- capture logs feed contour/report generation directly
- session quality clearly indicates real GPS vs estimated positions

Planned work:

- mission manifest ingestion for live capture
- frame capture persistence
- telemetry-to-frame synchronization
- mission replay primitives

### Phase 4: Field-Grade Reporting

Objective:
Turn reports into operational outputs rather than demo summaries.

Acceptance criteria:

- report includes mission metadata, data quality, maps, sample logs, and recommendations
- PDF is structured and printable
- logs are exportable and attributable to source captures
- contour maps warn when spatial spread is insufficient

Planned work:

- richer PDF layout
- report branding and summary blocks
- stronger disease/issue distribution sections
- report provenance and confidence annotations

### Phase 5: Model Hardening

Objective:
Shift analysis from generic fallback models to orchard-specific detection tuned for deployment.

Acceptance criteria:

- apple and soybean models can be versioned and selected explicitly
- fallback mode is visibly labeled as generic
- metrics and benchmark samples exist for each deployed model
- analysis pipeline can report which model version produced results

Planned work:

- model registry metadata
- benchmark dataset and validation scripts
- inference profiling for live vs batch modes
- orchard-specific calibration and confidence thresholds

### Phase 6: Operator UX

Objective:
Make the product feel like a real mission console instead of three separate tools.

Acceptance criteria:

- users can move from plan -> capture -> analyze -> export in one guided flow
- session history is visible
- warnings are contextual and actionable
- map, logs, and exports feel coherent and polished

## Definition Of "Real"

For this project, a feature is considered real only if:

1. The system can identify whether the data came from hardware, SITL, uploaded imagery, or a demo fallback.
2. The output keeps enough metadata to reproduce or audit the result later.
3. The UI does not silently fabricate coordinates, states, or mission quality.
4. The result can survive a server restart or be re-opened later as a session.

## Immediate Next Slice

The next engineering slice after the current session backbone is:

`Phase 2: Honest Flight Control`

Why this next:

- The drone dashboard still silently falls back to SITL.
- A field-grade product must make hardware/simulation mode explicit.
- This is the next highest-leverage truthfulness upgrade after mission persistence.

Concrete implementation target:

- Replace auto-SITL connect with explicit connection profiles in the flight UI.
- Add a backend-supported connection profile contract.
- Show whether the operator is in `hardware`, `sitl`, or `offline replay` mode.

## بازبینی پایلوت باغ سیب — ۲۰ نوامبر ۲۰۲۶

چهار نقش فرضی در دو دور بررسی مشارکت کردند. تصمیم سرمایه‌گذار فرضی، بررسی یک پایلوت محدود با تصویر مکان‌دار موجود بود. این گفت‌وگو تعهد مشتری، پیشنهاد سرمایه‌گذاری یا آزمون تجاری واقعی ایجاد نکرد.

| نقش | اعتراض | اصلاح یا معیار پذیرش |
| --- | --- | --- |
| مزرعه‌دار | رنگ نقشه برای پیدا کردن محل و ثبت نتیجه کافی نیست. | صف بازدید شامل مختصات، شناسهٔ مشاهده، دلیل، مرجع فایل و روش جانمایی است. CSV برای کار آفلاین، ستون خالی نتیجه و یادداشت زمینی دارد. |
| کارشناس کشاورزی | تاج پیشنهادی ممکن است یک درخت را چند قسمت کند یا چند درخت را یکی ببیند. زردی می‌تواند علت‌های مختلف داشته باشد. | ناحیهٔ پیشنهادی، قابل ارزیابی و فاقد جزئیات جدا نمایش داده می‌شوند. آستانهٔ آزمایشی ۱۸٪ زردی نقطه را برای مراجعه پیشنهاد می‌کند. خاکستری یعنی شواهد کافی در دسترس نیست. |
| مهندس فنی | مختصات بازدید باید دقیقاً متعلق به همان مشاهده‌ای باشد که تصویر شاهد و امتیاز را داده است. اجرای مسیر PX4 به‌تنهایی بارگذاری حصار و ثبت عکس را ثابت نمی‌کند. | نقطهٔ فهرست، نقشه و خروجی از همان مشاهده ساخته می‌شود. بازپخش و لاگ ساریس در کارت مستقل شبیه‌سازی قابل دسترسی هستند. ورود QGroundControl و خواندن مجدد مأموریت و حصار هنوز شرط مسیر پروازی‌اند. |
| سرمایه‌گذار | مسئلهٔ ارزش کسب‌وکار، وقت لازم برای پیدا کردن موارد قابل پیگیری و تعداد موارد جامانده است. | بازدید معمول و بازدید هدفمند در دو بلوک همتا مقایسه شوند. زمان کامل، نقاط یافته‌شده، موارد تأییدشده و موارد مهم جاافتاده ثبت شوند. |

پایلوت را با تصویر RGB مکان‌دار و دارای تاریخ، رقم و مرحلهٔ شناخته‌شده، در یک باغ هم‌مرحله و برگ‌دار شروع کنید. تعداد نقاطی را که بازرس می‌تواند بررسی کند پیش از دیدن نتایج تعیین کنید. بازرس بی‌خبر از امتیاز، نقاط اولویت‌دار و نمونه‌هایی از نقاط کم‌اولویت و نواحی بی‌داده را بررسی کند. زمان آماده‌سازی، پیمایش، مشاهده و ثبت گزارش را جدا بنویسید. هدف‌های پیشنهادی، یافتن حداقل ۹۰٪ نقاط منتخب و کاهش حداقل ۲۰٪ زمان برای همان تعداد یافتهٔ تأییدشده با بررسی موارد مهم جامانده‌اند. این درصدها معیار پیشنهادی‌اند و نتیجهٔ اندازه‌گیری‌شده ندارند. پذیرش تجاری با درخواست واقعی بهره‌بردار برای ادامه مشخص می‌شود.

در نمایش فنی، تصویر واقعی باغ کبک آزمون گردش‌کار است. کران WGS84 از فرادادهٔ GeoTIFF آمده و پوشش فعلی بر اساس کران مستطیلی است. شناسایی حفره‌های داخلی تصویر در دامنهٔ این نسخه نیست. در قطعهٔ آزمایشی ۷۸ ناحیهٔ پیشنهادی، ۷۰ ناحیهٔ قابل ارزیابی، ۸ ناحیهٔ کم‌جزئیات و ۴۵ نقطهٔ پیشنهادی بازدید ثبت شد. حجم زیاد ارجاع در این قطعهٔ کوچک نشان می‌دهد اولویت‌ها باید روی تصویر فصل رشد و با بازدید زمینی کالیبره شوند. دادهٔ ساریس جداگانه از اجرای کواد در PX4 SIH مانده است. تخمین برداشت و تشخیص بیماری در مزرعه به دادهٔ مرجع مستقل نیاز دارند.

**متن کوتاه ارائه**

AgriVision از تصویر مکان‌دار باغ سیب، فهرستی از نقاط بازدید زمینی با مختصات، دلیل اولویت و مرجع تصویر می‌سازد. در شبیه‌سازی ساریس، کواد هر پنج ردیف برنامه‌ریزی‌شده را طی کرد و مسیر در لاگ PX4 ثبت شد. پایلوت در دو بلوک مشابه می‌سنجد که این فهرست زمان پیدا کردن و تأیید موارد قابل پیگیری را چقدر تغییر می‌دهد و چه مواردی جا می‌مانند.

[شواهد پرواز ساریس](outputs/Souris-SITL-2026-11-20/README.md) · [منبع تصویر پهپادی کبک](https://data.mendeley.com/datasets/np3b29z5z2/1) · [خروجی بازدید نمونه](outputs/scouting-pilot-review-2026-11-20/quebec-scouting-visits.csv)
