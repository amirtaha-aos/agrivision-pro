import React, {useState, useEffect} from 'react';
import {API_CONFIG} from './api/config';
import {readPreference, saveFieldEntries} from './preferences';
import {parseBoundary} from './farmBoundary';
import ScoutingReport from './ScoutingReport';
import PilotEvidence from './PilotEvidence';
import SurveyMap from './SurveyMap';
import SurveySorties from './SurveySorties';
import SurveyContinuation from './SurveyContinuation';

function savedSurvey() {
  try {
    const inputs = JSON.parse(readPreference('agrivision-survey'))?.inputs;
    return Array.isArray(inputs?.boundary) && inputs.home ? inputs : null;
  } catch {
    return null;
  }
}

export default function FieldOperations({darkMode, language}) {
  const fa=language==='fa';
  const t=(en,per)=>fa?per:en;
  const [lastSurvey,setLastSurvey]=useState(savedSurvey);
  const [boundary,setBoundary]=useState(()=>readPreference('agrivision-boundary')||'');
  const [home,setHome]=useState(()=>readPreference('agrivision-home')||'');
  const [values,setValues]=useState({home_amsl_m:0,boundary_clearance_m:3,altitude_m:30,speed_mps:4,endurance_min:20,reserve_percent:30,headwind_mps:0,horizontal_fov_deg:70,vertical_fov_deg:52,side_overlap:.7,forward_overlap:.8,swap_minutes:5});
  const [fieldCatalog,setFieldCatalog]=useState(null), [testField,setTestField]=useState(null);
  const [plan,setPlan]=useState(null),[report,setReport]=useState(null),[model,setModel]=useState(null);
  const [batteryAdvice,setBatteryAdvice]=useState(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[approved,setApproved]=useState(false);
  const [raster,setRaster]=useState(null), [boundsText,setBoundsText]=useState('');
  useEffect(() => {
    const controller = new AbortController();
    fetch('/real-field-surveys.json', {signal: controller.signal})
      .then(response => response.ok ? response.json() : null)
      .then(setFieldCatalog)
      .catch(() => {});
    return () => controller.abort();
  }, []);
  const [inspection,setInspection]=useState(null),[inspectionCrop,setInspectionCrop]=useState('apple'),[inspectionView,setInspectionView]=useState('canopy');
  useEffect(()=>{const ac=new AbortController();fetch(API_CONFIG.MAVLINK_API+'/api/operations/model',{signal:ac.signal}).then(r=>r.ok?r.json():null).then(setModel).catch(()=>{});return()=>ac.abort();},[]);
  useEffect(()=>{
    setBatteryAdvice(null);
    if (!plan || !approved) return undefined;
    const ac = new AbortController();
    let timer, expiry;
    async function check() {
      const started = performance.now();
      try {
        const root = API_CONFIG.MAVLINK_API;
        const response = await fetch(root+'/api/telemetry',{signal:ac.signal});
        const telemetry = await response.json();
        const age = telemetry.battery_position_age_seconds;
        if (!response.ok || !telemetry.telemetry_fresh || !telemetry.position_fresh || !Number.isFinite(age) || age > 3 || telemetry.battery_percentage==null || telemetry.battery_percentage<0 || !telemetry.armed) {
          if (!ac.signal.aborted) setBatteryAdvice(null);
          return;
        }
        const {inputs,boundary,home} = plan;
        const payload = {
          boundary,home,position:{lat:telemetry.latitude,lon:telemetry.longitude},
          battery_percent:telemetry.battery_percentage,telemetry_age_seconds:age,
          observed_drain_percent_per_minute:100/inputs.endurance_min,
          altitude_m:Math.max(0, telemetry.altitude_relative),
          return_groundspeed_mps:inputs.speed_mps-inputs.headwind_mps,
          reserve_percent:inputs.reserve_percent,next_segment_seconds:30
        };
        const margin = await fetch(root+'/api/operations/battery',{
          method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:ac.signal
        });
        const data = margin.ok ? await margin.json() : null;
        if (ac.signal.aborted) return;
        clearTimeout(expiry);
        const remaining = 3000 - age * 1000 - (performance.now() - started);
        setBatteryAdvice(remaining > 0 ? data : null);
        if (remaining > 0) expiry = setTimeout(() => setBatteryAdvice(null), remaining);
      } catch {
        if (!ac.signal.aborted) setBatteryAdvice(null);
      } finally {
        if (!ac.signal.aborted) timer = setTimeout(check,2000);
      }
    }
    check();
    return ()=>{ac.abort();clearTimeout(timer);clearTimeout(expiry);};
  },[plan,approved]);

  const fields=[['boundary_clearance_m','Horizontal boundary clearance (m)','حاشیهٔ افقی مرز (متر)'],['home_amsl_m','Home elevation AMSL (m)','ارتفاع پایگاه از سطح دریا'],['altitude_m','Height above home (m)','ارتفاع نسبت به خانه (متر)'],['speed_mps','Flight speed (m/s)','سرعت پرواز'],['endurance_min','Measured endurance (min)','دوام اندازه‌گیری‌شدهٔ باتری (دقیقه)'],['reserve_percent','Battery reserve (%)','ذخیرهٔ باتری (درصد)'],['headwind_mps','Headwind allowance (m/s)','باد مخالف طراحی'],['horizontal_fov_deg','Camera horizontal FOV (°)','زاویهٔ افقی دوربین'],['vertical_fov_deg','Camera vertical FOV (°)','زاویهٔ عمودی دوربین'],['side_overlap','Side overlap (0–1)','همپوشانی جانبی'],['forward_overlap','Forward overlap (0–1)','همپوشانی طولی'],['swap_minutes','Battery swap / rest (min)','تعویض باتری و استراحت (دقیقه)']];
  const control='rounded-lg border border-emerald-600/40 bg-transparent p-2 w-full';
  function invalidate(){setTestField(null);setPlan(null);setApproved(false);setBatteryAdvice(null);}
  function coordinates(text) {
    try { return parseBoundary(text); }
    catch { throw Error(t('Use one latitude,longitude pair per line','هر سطر یک جفت عرض و طول جغرافیایی')); }
  }
  async function api(path,body){const r=await fetch(API_CONFIG.MAVLINK_API+'/api/operations/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});if(!r.ok){const e=await r.json();throw Error(typeof e.detail==='string'?e.detail:JSON.stringify(e.detail));}return r;}
  async function importBoundary(file) {
    if (!file) return;
    try {
      if (file.size > 2e6) throw Error(t('GeoJSON limit is 2 MB','حداکثر اندازهٔ GeoJSON دو مگابایت است'));
      const document = JSON.parse(await file.text());
      const node = document.type==='FeatureCollection' && document.features?.length===1 ? document.features[0] : document;
      const geometry = node.type==='Feature' ? node.geometry : node;
      if (geometry?.type!=='Polygon'||geometry.coordinates.length!==1) {
        throw Error(t('Use one WGS84 Polygon without holes','یک چندضلعی WGS84 بدون حفره وارد کن'));
      }
      const ring = geometry.coordinates[0];
      if (ring.length<4 || ring.length>81 || ring.some(p=>!Array.isArray(p)||!Number.isFinite(p[0])||!Number.isFinite(p[1]))) {
        throw Error(t('The boundary must have 3–80 valid corners','مرز باید ۳ تا ۸۰ گوشهٔ معتبر داشته باشد'));
      }
      const first = ring[0], last=ring[ring.length-1];
      if(first[0]!==last[0]||first[1]!==last[1]) throw Error(t('GeoJSON ring must close','حلقهٔ GeoJSON باید بسته باشد'));
      setReport(null);
      setBoundary(ring.slice(0,-1).map(([lon,lat])=>lat+','+lon).join('\n'));
      setError('');
      invalidate();
    } catch(e) {setError(e.message);}
  }
  async function generate(selected = null, savedInputs = null) {
    setBusy(true);
    setError('');
    setApproved(false);
    setPlan(null);
    try {
      let body = selected?.request || savedInputs;
      let fieldBoundary = boundary;
      let station = home;
      if (body) {
        const {boundary: _boundary, home: _home, ...testValues} = body;
        fieldBoundary = _boundary.map(p => p.lat+','+p.lon).join('\n');
        station = _home.lat+','+_home.lon;
        setValues(testValues);
        setBoundary(fieldBoundary);
        setHome(station);
        setReport(null);
      } else {
        const homes=coordinates(station);
        if(homes.length!==1) throw Error(t('Select one home / swap station','یک پایگاه پرواز و تعویض باتری مشخص کن'));
        body={...values,boundary:coordinates(fieldBoundary),home:homes[0]};
      }
      const p = await (await api('plan',body)).json();
      setTestField(selected);
      setPlan(p);
      try {
        saveFieldEntries({
          'agrivision-survey': JSON.stringify(p),
          'agrivision-boundary': fieldBoundary,
          'agrivision-home': station,
        });
        setLastSurvey(p.inputs);
      } catch {
        setError('Plan ready, but browser storage is unavailable or full. Download the route before leaving.');
      }
    } catch(e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function download(number, format, checkpoint = null) {
    setError('');
    try {
      const root = checkpoint ? 'resume/export/' : 'export/';
      const response = await api(root + number + '?format=' + format, checkpoint || plan.inputs);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = (checkpoint ? 'resume-sortie-' : 'sortie-') + number + '.' + format;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(e.message);
    }
  }
  function saveReport(result) {
    setReport(result);
    try {
      saveFieldEntries({
        'agrivision-field-report': JSON.stringify(result),
        'agrivision-boundary': boundary,
      });
    }
    catch {setError(t('Map storage is full. Use the GeoJSON download.','حافظهٔ نقشه پر است. فایل GeoJSON را دانلود کن.'));}
  }

  function downloadJson(name, data) {
    const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
    const a=document.createElement('a');
    a.href=url;
    a.download=name;
    a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }

  async function inspectOrthomosaic() {
    setBusy(true);
    setError('');
    try {
      const values=boundsText.trim().split(/[,\s]+/).map(Number);
      if(values.length!==4||values.some(v=>!Number.isFinite(v))) {
        throw Error(t('Enter west, south, east, north.','کران‌های غرب، جنوب، شرق و شمال را وارد کن.'));
      }
      const [west,south,east,north]=values;
      const body=new FormData();
      body.append('file',raster);
      body.append('crop',inspectionCrop);
      body.append('metadata',JSON.stringify({boundary:coordinates(boundary),bounds:{west,south,east,north}}));
      const response=await fetch(API_CONFIG.MAVLINK_API+'/api/operations/orthomosaic',{method:'POST',body});
      const result=await response.json();
      if(!response.ok) throw Error(typeof result.detail==='string'?result.detail:JSON.stringify(result.detail));
      saveReport(result);
    } catch(e) {setError(e.message);}
    finally {setBusy(false);}
  }

  async function readReport(file){if(!file)return;setBusy(true);setError('');try{if(file.size>8e6)throw Error('Maximum report input is 8 MB');const body=JSON.parse(await file.text());body.boundary=coordinates(boundary);const r=await(await api('report',body)).json();saveReport(r);}catch(e){setError(e.message);}finally{setBusy(false);}}
  async function inspectImage(file){if(!file)return;setBusy(true);setError('');setInspection(null);try{const body=new FormData();body.append('file',file);body.append('crop',inspectionCrop);body.append('view',inspectionView);const r=await fetch(API_CONFIG.MAVLINK_API+'/api/operations/inspect',{method:'POST',body});const data=await r.json();if(!r.ok)throw Error(data.detail);setInspection(data);}catch(e){setError(e.message);}finally{setBusy(false);}}
  function template(){const data={observations:[],radius_m:15,grid_m:5,yield_samples_kg_m2:[],representative_sampling_confirmed:false};const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='field-observations.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  const seedlingCount = inspection?.seedling_plot_count;
  const seedlingStatus = {
    recapture_required: t('Retake the image', 'دوباره عکس بگیر'),
    insufficient_detail: t('Upload a higher-resolution image', 'تصویری با وضوح بیشتر وارد کن'),
    model_unavailable: t('Count model unavailable', 'مدل شمارش در دسترس نیست'),
  };
  const qualityIssue = {
    blur_or_low_texture: t('Low image detail', 'جزئیات تصویر کم است'),
    underexposed: t('Too dark', 'تصویر بیش‌ازحد تاریک است'),
    clipped_highlights: t('Overexposed regions', 'بخش‌هایی از تصویر نوردهی بیش‌ازحد دارند'),
    outside_count_exposure_range: t('Lighting is outside the count model’s tested range', 'نور تصویر بیرون از محدودهٔ آزموده‌شدهٔ مدل شمارش است'),
  };

  return <fieldset disabled={busy} dir={fa?'rtl':'ltr'} className={'border rounded-2xl p-5 mb-8 '+(darkMode?'bg-gray-800 border-gray-700':'bg-emerald-50/90 border-emerald-300')}>
    <h2 className="text-xl font-semibold mb-3">{t('Field operations · PX4','عملیات مزرعه · PX4')}</h2>
    <PilotEvidence language={language} />
    <p className="text-sm mb-4">{t('Locate the farm in Coordinates, draw its boundary and choose a home station. Or enter surveyed coordinates below.','در بخش مختصات، مزرعه را پیدا کن، مرز را رسم کن و پایگاه را مشخص کن. مختصات برداشت‌شده را هم می‌توانی اینجا وارد کنی.')}</p>
    {fieldCatalog?.fields?.length > 0 && <div className="border border-emerald-600/30 rounded-xl p-3 mb-4">
      <label className="flex flex-wrap items-center gap-3">
        {t('Published parcel test','آزمون با قطعهٔ منتشرشده')}
        <select className={control} value={testField?.id || ''} disabled={busy} onChange={e=>{
          const field = fieldCatalog.fields.find(f=>f.id===e.target.value);
          if (field) generate(field);
        }}>
          <option value="" disabled>{t('Choose an irregular farm','یک مزرعهٔ نامنظم انتخاب کن')}</option>
          {fieldCatalog.fields.map(f=><option key={f.id} value={f.id}>{fa ? f.name_fa : f.name}</option>)}
        </select>
      </label>
      <p className="text-sm mt-2">{t('Published boundaries. Home, camera and pack are simulation inputs.','مرزها منتشرشده‌اند. پایگاه، دوربین و باتری ورودی شبیه‌ساز هستند.')} <a className="underline" href={fieldCatalog.license_url} target="_blank" rel="noreferrer">{fieldCatalog.source_description}</a></p>
    </div>}
    {plan&&<div className="my-5 space-y-3"><p>{plan.area_ha} ha · {plan.total_minutes} {t('min including swaps','دقیقه با تعویض باتری')} · {plan.heading_deg}° · {t('Image interval','فاصلهٔ عکس')} {plan.trigger_distance_m} m</p>
      <p className="text-sm text-amber-700 dark:text-amber-300">{t('Planning preview. Terrain and obstacle clearance are unverified.','پیش‌نمایش طرح. فاصله از زمین و موانع هنوز تأیید نشده است.')}</p>
      {plan.candidate_headings != null && <p>{plan.candidate_headings} {t('headings compared','جهت مقایسه شد')} · {plan.estimated_image_coverage_percent}% {t('modeled image coverage on level ground','پوشش تخمینی تصویر روی زمین هموار')}</p>}
      <SurveyMap key={testField?.id || 'custom'} plan={plan} field={testField} fa={fa} />
    </div>}
    <div className="grid md:grid-cols-2 gap-4"><label>{t('Confirmed boundary · latitude, longitude','مرز تأییدشده · عرض، طول جغرافیایی')}<textarea dir="ltr" rows={5} className={control} value={boundary} onChange={e=>{setBoundary(e.target.value);setReport(null);invalidate();}}/></label><label>{t('Home / battery swap station · latitude, longitude','پایگاه پرواز و تعویض باتری · عرض، طول')}<input dir="ltr" className={control} value={home} onChange={e=>{setHome(e.target.value);invalidate();}}/><p className="text-sm mt-3">{t('Defaults describe an assumed camera and endurance. Enter measured values before export.','مقادیر اولیهٔ دوربین و باتری فرضی‌اند. پیش از خروجی گرفتن، مقادیر واقعی را وارد کن.')}</p></label></div>
    <label className="block mt-3">{t('Import confirmed WGS84 boundary (GeoJSON)','وارد کردن مرز تأییدشدهٔ مزرعه (GeoJSON)')}
      <input className="block" type="file" accept=".json,.geojson" onChange={e=>importBoundary(e.target.files[0])}/>
    </label>
    <div className="grid sm:grid-cols-2 lg:grid-cols-5 gap-3 my-4">{fields.map(([key,en,per])=><label className="text-sm" key={key}>{t(en,per)}<input className={control} type="number" step="any" value={values[key]} onChange={e=>{setValues({...values,[key]:e.target.value===''?'':Number(e.target.value)});invalidate();}}/></label>)}</div>
    <button disabled={busy} onClick={()=>generate()} className="rounded-xl bg-emerald-950 text-emerald-50 px-5 py-3 disabled:opacity-50">{busy?t('Working…','در حال محاسبه…'):t('Calculate sorties','محاسبهٔ نوبت‌های پرواز')}</button>
    {!plan && lastSurvey && <button type="button" className="mx-3 underline"
      onClick={() => generate(null, lastSurvey)}>
      {t('Open last survey', 'باز کردن آخرین طرح پرواز')}
    </button>}
    {error&&<p role="alert" className="text-red-600 mt-3 break-words">{error}</p>}
    {plan&&<div className="mt-5 space-y-4">
      <label className="flex gap-2 items-start"><input type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/>{t('I have reviewed the boundary, home, camera, terrain, obstacles and battery assumptions. Prepare files for QGroundControl review.','مرز، پایگاه، دوربین، زمین، موانع و فرض‌های باتری را بررسی کردم. فایل‌ها برای بازبینی در QGroundControl آماده شوند.')}</label>
      {approved && <p role="status" className={'p-3 rounded-lg '+(batteryAdvice?.action==='return_now'?'bg-red-100 text-red-900':'bg-emerald-900/10')}>
        {batteryAdvice?.action==='return_now'?t('Return now · battery margin below next segment','الان برگرد · حاشیهٔ باتری کمتر از قطعهٔ بعدی است'):
          batteryAdvice?.action==='continue'?t('Estimated return margin · nominal battery endurance','حاشیهٔ تخمینی برگشت بر اساس دوام اسمی باتری'):
          batteryAdvice?.action==='outside_geofence'?t('Aircraft outside confirmed boundary','پهپاد خارج از مرز تأییدشده است'):
          t('Return margin awaiting fresh in-flight GPS and battery data','حاشیهٔ برگشت در انتظار GPS و باتری تازه در پرواز است')}
        {batteryAdvice?.return_margin_seconds!=null && ' · '+batteryAdvice.return_margin_seconds+' s'}
      </p>}
      <SurveySorties sorties={plan.sorties} approved={approved} download={download} t={t} />
      <p className="text-sm">{t('CSV columns use east/north metres relative to home, WGS84 coordinates and relative altitude. The Skybrush ZIP contains a time-sampled animation preview for Blender. Use the .plan file for QGroundControl.','ستون‌های CSV شامل متر شرقی/شمالی نسبت به پایگاه، مختصات WGS84 و ارتفاع نسبی‌اند. فایل ZIP اسکای‌براش پیش‌نمایش زمان‌دار مسیر را برای بلندر دارد. فایل .plan مخصوص QGroundControl است.')}</p>
      {plan.sorties.length > 0 && <SurveyContinuation plan={plan} field={testField} fa={fa} api={api} download={download} />}
    </div>}
    <div className="border-t border-emerald-600/20 mt-6 pt-4"><h3>{t('Inspect a real image with the trained model','بررسی تصویر واقعی با مدل آموزش‌دیده')}</h3><div className="flex flex-wrap gap-3 my-3"><select aria-label="Inspection crop" className={control} value={inspectionCrop} onChange={e=>{setInspectionCrop(e.target.value);setInspectionView('canopy');setInspection(null);}}><option value="apple">{t('Apple','سیب')}</option><option value="soybean">{t('Soybean','سویا')}</option></select><select aria-label="Image view" className={control} value={inspectionView} onChange={e=>{setInspectionView(e.target.value);setInspection(null);}}><option value="canopy">{t('Canopy / aerial','تاج / هوایی')}</option><option value="leaf">{t('Close leaf','برگ نزدیک')}</option>{inspectionCrop==='soybean' && <option value="seedling_plot">{t('Top-down soybean seedling plot','قطعهٔ نشای سویا، عمودی از بالا')}</option>}</select><input aria-label="Inspect image" type="file" accept="image/*" onChange={e=>inspectImage(e.target.files[0])}/></div>{inspectionView==='seedling_plot' && <p className="text-sm mb-2">{t('Use a single top-down plot of separated seedlings at similar scale to the research data.', 'یک قطعهٔ نشا با بوته‌های مجزا و تصویر عمودی در مقیاس مشابه دادهٔ پژوهشی وارد کن.')}</p>}
    {seedlingCount && <p role="status">
      {inspection.filename} · {seedlingCount.seedlings != null
        ? t('Research count estimate', 'برآورد پژوهشی شمارش') + ' ' + seedlingCount.seedlings
        : seedlingStatus[seedlingCount.status] ?? seedlingCount.status}
      {seedlingCount.quality?.issues.map(issue => ' · ' + (qualityIssue[issue] ?? issue))}
    </p>}
    {inspection?.prediction&&<p>{inspection.filename} · {inspection.prediction.status} · {inspection.prediction.status==='review_candidate' ? inspection.prediction.label : '—'} · {t('Candidate crowns','تاج‌های احتمالی')} {inspection.visible_candidates} · {t('Field verification required','نیازمند بررسی میدانی')}</p>}</div>
    <div className="border-t border-emerald-600/20 mt-6 pt-4"><h3>{t('Georeferenced customer report','گزارش مکان‌دار مشتری')}</h3><p className="text-sm my-2">{t('Import reviewed plant observations with stable plant_id, lat, lon, concern (0–1), source_image and location_method.','مشاهدات بررسی‌شدهٔ گیاه را با plant_id ثابت، lat، lon، concern بین صفر و یک، source_image و location_method وارد کن.')}</p><button className="underline mr-3" onClick={template}>{t('Download input template','قالب ورودی')}</button><input aria-label={t('Field observations JSON','مشاهدات مزرعه JSON')} type="file" accept=".json" onChange={e=>readReport(e.target.files[0])}/>
    <div className="mt-4 grid md:grid-cols-2 gap-3">
      <label>{t('Rectified north-up RGB orthomosaic (16 MiB)', 'ارتوموزائیک RGB تصحیح‌شده با شمال رو به بالا (۱۶ مگابایت)')}
        <input className={control} type="file" accept="image/*" onChange={e=>setRaster(e.target.files[0]||null)}/>
      </label>
      <label>{t('WGS84 image edges · West, South, East, North', 'کران تصویر WGS84 · غرب، جنوب، شرق، شمال')}
        <input dir="ltr" className={control} value={boundsText} onChange={e=>setBoundsText(e.target.value)}/>
      </label>
      <button className="rounded-xl px-4 py-2 bg-emerald-950 text-emerald-50 disabled:opacity-50" disabled={busy||!raster}
        onClick={inspectOrthomosaic}>{t('Analyze orthomosaic and build map','تحلیل ارتوموزائیک و ساخت نقشه')} · {inspectionCrop==='apple'?t('Apple','سیب'):t('Soybean','سویا')}</button>
    </div>
    {report && <ScoutingReport report={report} language={language} downloadJson={downloadJson} />}
    <details className="mt-4 text-sm">
      <summary>{t('Pre-harvest disease coverage', 'پوشش بیماری‌های پیش از برداشت')}</summary>
      <ul className="list-disc list-inside mt-2 space-y-2">
        <li>{t('Apple · training labels include scab, rust, powdery mildew, mosaic and several leaf spots. Fire blight, cankers and fruit-rot diagnoses require separate labels and evaluation.',
          'سیب · برچسب‌های آموزش شامل لکهٔ سیاه، زنگ، سفیدک پودری، موزاییک و چند نوع لکهٔ برگی است. آتشک، شانکر و پوسیدگی میوه به داده و ارزیابی جدا نیاز دارند.')} <a className="underline" href="https://cropipm.omafra.gov.on.ca/en-ca/crops/apples/diseases" target="_blank" rel="noreferrer">Ontario Crop IPM</a></li>
        <li>{t('Soybean · leaf labels include rust, mosaic, Septoria brown spot and frogeye leaf spot. Available aerial classes are narrower. Root and stem diseases require different evidence.',
          'سویا · برچسب‌های برگ شامل زنگ، موزاییک، لکهٔ قهوه‌ای سپتوریا و لکهٔ چشم‌قورباغه‌ای است. کلاس‌های دادهٔ هوایی محدودترند. بیماری‌های ریشه و ساقه به شواهد دیگری نیاز دارند.')} <a className="underline" href="https://www.apsnet.org/edcenter/resources/commonnames/Pages/Soybean.aspx" target="_blank" rel="noreferrer">APS</a></li>
      </ul>
    </details>
    <p className="text-sm mt-3">{t('New model','مدل جدید')} · {model?.status||t('Status unavailable','وضعیت در دسترس نیست')}{model?.macro_f1!=null&&` · F1 ${model.macro_f1.toFixed(3)}`} · {t('Field validation','اعتبارسنجی میدانی')} {model?.field_validated?t('complete','انجام شده'):t('pending','انجام نشده')}</p>
    {model?.soybean_plot_count && <p className="text-sm mt-2">
      {t('Soybean seedling model · held-out research plots','مدل شمارش نشای سویا · قطعه‌های آزمون مجموعهٔ پژوهشی')} · MAE {model.soybean_plot_count.test_mae.toFixed(1)} {t('plants per plot','بوته در قطعه')} · {model.soybean_plot_count.plots.test} {t('test plots','قطعهٔ آزمون')}
    </p>}</div>
  </fieldset>;
}
