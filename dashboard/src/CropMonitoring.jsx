import React, { useEffect, useRef, useState } from 'react';
import { API_CONFIG } from './api/config';
import MonitoringHistory from './MonitoringHistory';
import RealVideoSamples from './RealVideoSamples';

const localDate = () => {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
};

export default function CropMonitoring({ darkMode, language = 'en' }) {
  const fa = language === 'fa';
  const txt = (en, persian) => fa ? persian : en;
  const [catalog, setCatalog] = useState(null);
  const [crop, setCrop] = useState('apple');
  const [stage, setStage] = useState('unknown');
  const [view, setView] = useState('aerial');
  const [source, setSource] = useState('video');
  const [file, setFile] = useState(null);
  const [context, setContext] = useState({ observed_on: '', country: '', province: '', cultivar: '', field_id: '', mission_id: '', drone_id: '', plot_id: '', acquisition_profile: '', expected_harvest: '' });
  const [samples, setSamples] = useState([]);
  const [locations, setLocations] = useState([]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const controller = useRef(null);
  const sampleId = useRef(0);
  const inputClass = `w-full rounded-lg border p-2 ${darkMode ? 'bg-gray-700 border-gray-600' : 'bg-emerald-50/80 border-emerald-200'}`;
  useEffect(() => {
    const ac = new AbortController();
    fetch(`${API_CONFIG.IMAGE_API}/api/monitoring/catalog`, { signal: ac.signal })
      .then(r => { if (!r.ok) throw new Error('Monitoring service unavailable (8001)'); return r.json(); })
      .then(setCatalog).catch(e => { if (e.name !== 'AbortError') setError(e.message); });
    return () => { ac.abort(); controller.current?.abort(); };
  }, []);

  function updateContext(key, value) { setContext(c => ({ ...c, [key]: value })); setResult(null); }
  function changeCrop(value) { setCrop(value); setStage('unknown'); setSamples([]); setResult(null); setContext(c => ({...c, expected_harvest: ''})); }

  async function run(survey = false) {
    setError(''); setNotice(''); if (!survey) setResult(null); setBusy(true);
    controller.current = new AbortController();
    try {
      const meta = { ...context, crop, stage, view, frame_locations: locations,
        observed_on: context.observed_on || (source === 'live' ? localDate() : null),
        country: context.country || 'ZZ',
        field_id: context.field_id || 'unassigned', mission_id: context.mission_id || 'unassigned', drone_id: context.drone_id || 'unassigned',
        expected_harvest: context.expected_harvest || null,
        yield_samples: survey ? [] : samples.map(s => {
          if (Object.values(s).some(v => v === '')) throw new Error(txt('Complete every sample field or remove the sample.', 'تمام فیلدهای نمونه را تکمیل کنید یا نمونه را حذف کنید.'));
          return Object.fromEntries(Object.entries(s).map(([key, value]) => [key, key === 'zone' ? value : Number(value)]));
        }) };
      let options;
      if (source === 'plan' || source === 'live') {
        options = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(meta) };
      } else {
        if (!file) throw new Error(txt('Select a file first.', 'ابتدا فایل را انتخاب کنید.'));
        if (file.size > (source === 'image' ? 24 : 512) * 1024 * 1024) throw new Error(txt('File is too large.', 'حجم فایل بیش از حد مجاز است.'));
        const form = new FormData(); form.append('file', file); form.append('context', JSON.stringify(meta));
        options = { method: 'POST', body: form };
      }
      const response = await fetch(`${API_CONFIG.IMAGE_API}/api/monitoring/${survey ? 'video-survey' : source}`, { ...options, signal: controller.current.signal });
      if (survey && response.ok) {
        const url = URL.createObjectURL(await response.blob());
        const a = document.createElement('a'); a.href = url; a.download = `rgb-survey-${context.observed_on || 'undated'}.zip`; a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        setNotice(txt('Survey input downloaded. Extract the ZIP and inspect survey_manifest.json before reconstruction. This is not a 3D scan.', 'ورودی بازسازی دانلود شد. ZIP را باز و survey_manifest.json را پیش از بازسازی بررسی کنید. این فایل هنوز اسکن سه‌بعدی نیست.'));
        return;
      }
      const payload = await response.json();
      if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : payload.detail?.map(x => `${x.loc.join('.')}: ${x.msg}`).join('; ') || 'Analysis failed');
      setResult(payload);
    } catch (e) {
      if (e.name !== 'AbortError') setError(e.message);
    } finally { setBusy(false); }
  }
  function addSample() {
    const zone = `zone-${++sampleId.current}`;
    setSamples(s => [...s, { zone, density_per_ha: '', sampled_units: '', organs_count: '',
      mature_mass_g_low: '', mature_mass_g_high: '', ...(crop === 'soybean' ? { seeds_per_pod: '' } : {}) }]);
    setResult(null);
  }
  function download(data, suffix) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
    const a = document.createElement('a'); a.href = url; a.download = `crop-monitoring-${context.observed_on || 'undated'}-${Date.now()}.${suffix}`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const sampleLabels = {
    zone: txt('Zone', 'قطعه'), density_per_ha: crop === 'apple' ? txt('Trees / ha', 'درخت در هکتار') : txt('Plants / ha', 'بوته در هکتار'),
    sampled_units: crop === 'apple' ? txt('Sampled trees', 'تعداد درخت نمونه') : txt('Sampled plants', 'تعداد بوته نمونه'),
    organs_count: crop === 'apple' ? txt('Total counted fruit', 'کل میوه شمارش‌شده') : txt('Total filled pods', 'کل غلاف‌های دارای دانه'),
    mature_mass_g_low: crop === 'apple' ? txt('Mature fruit g · low', 'وزن سیب رسیده، گرم · حد پایین') : txt('Mature seed g · low', 'وزن یک دانه رسیده، گرم · حد پایین'),
    mature_mass_g_high: crop === 'apple' ? txt('Mature fruit g · high', 'وزن سیب رسیده، گرم · حد بالا') : txt('Mature seed g · high', 'وزن یک دانه رسیده، گرم · حد بالا'),
    seeds_per_pod: txt('Mean seeds / pod', 'میانگین دانه در غلاف'),
  };
  return <section aria-label="Crop monitoring" dir={fa ? 'rtl' : 'ltr'} className={`rounded-2xl border shadow-lg p-5 sm:p-7 mb-8 ${darkMode ? 'bg-gray-800 border-gray-700' : 'bg-emerald-100/70 backdrop-blur-xl border-emerald-300'}`}>
    <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
      <h2 className="text-2xl font-bold">{txt('Crop monitoring & yield evidence', 'پایش محصول و شواهد برآورد برداشت')}</h2>
      <span className="rounded-full bg-emerald-950 text-emerald-50 px-3 py-1 text-sm">{txt('Canada pilot · Apple & Soybean', 'پایلوت کانادا · سیب و سویا')}</span>
    </div>
    <p className="text-sm mb-5">{txt('Images, recorded video and fresh drone frames use one analysis path. RGB colour is a scouting cue; pest diagnosis and yield accuracy are not yet field-validated.', 'تصویر، ویدیوی ذخیره‌شده و فریم تازه پهپاد از یک مسیر تحلیل می‌شوند. رنگ تصویر نشانه‌ای برای بازدید مزرعه است؛ دقت تشخیص آفت و عملکرد هنوز در مزرعه اعتبارسنجی نشده است.')}</p>
    <RealVideoSamples darkMode={darkMode} language={language} />
    <fieldset disabled={busy} className="space-y-4">
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <label>{txt('Crop', 'محصول')}<select className={inputClass} value={crop} onChange={e => changeCrop(e.target.value)}><option value="apple">{txt('Apple', 'سیب')}</option><option value="soybean">{txt('Soybean', 'سویا')}</option></select></label>
        <label>{txt('Observed growth stage', 'مرحله رشد مشاهده‌شده')}<select className={inputClass} value={stage} onChange={e => {setStage(e.target.value); setResult(null);}}><option value="unknown">{txt('Unknown — needs field check', 'نامشخص — نیاز به بازدید')}</option>{catalog?.crops[crop]?.map(s => <option key={s.id} value={s.id}>{s.label}</option>)}</select></label>
        <label>{txt('Viewpoint', 'نوع نما')}<select className={inputClass} value={view} onChange={e => {setView(e.target.value);setResult(null);}}><option value="aerial">{txt('Aerial','هوایی')}</option><option value="canopy">{txt('Side canopy','تاج از کنار')}</option><option value="closeup">{txt('Close-up','نمای نزدیک')}</option></select></label>
        <label>{txt('Input', 'ورودی')}<select className={inputClass} value={source} onChange={e => {setSource(e.target.value); setFile(null); setLocations([]); setResult(null);}}>{[['image','Image','تصویر'],['video','Recorded video','ویدیوی ذخیره‌شده'],['live','Fresh camera frame','فریم تازه دوربین'],['plan','Plan & measured samples only','فقط برنامه و نمونه‌های اندازه‌گیری‌شده']].map(([id,en,faText]) => <option key={id} value={id}>{txt(en,faText)}</option>)}</select></label>
        <label>{txt('Observation date (if known)', 'تاریخ مشاهده، اگر مشخص است')}<input className={inputClass} type="date" value={context.observed_on} onChange={e => updateContext('observed_on', e.target.value)} /></label>
        {['cultivar','province','field_id','plot_id','mission_id','drone_id','acquisition_profile'].map(key => <label key={key}>{({cultivar:txt('Cultivar','رقم'),province:txt('Province / region','استان / منطقه'),field_id:txt('Field ID','شناسه مزرعه'),plot_id:txt('Plot ID','شناسه قطعه'),mission_id:txt('Mission ID','شناسه مأموریت'),drone_id:txt('Drone ID','شناسه پهپاد'),acquisition_profile:txt('Capture profile ID','شناسه پروفایل تصویربرداری')})[key]}<input className={inputClass} value={context[key]} onChange={e => updateContext(key,e.target.value)} /></label>)}
        <label>{txt('Country code', 'کد کشور')}<input className={inputClass} maxLength={2} placeholder="CA" value={context.country} onChange={e => updateContext('country',e.target.value.toUpperCase())} /></label>
        {crop === 'apple' && <label>{txt('Expected harvest (optional)', 'برداشت مورد انتظار (اختیاری)')}<input className={inputClass} type="date" value={context.expected_harvest} onChange={e => updateContext('expected_harvest', e.target.value)} /></label>}
      </div>
      <p className="text-xs">{txt('For repeat visits, keep the same plot ID and capture-profile ID (camera, route, view and exposure). These IDs do not automatically align images.', 'برای نوبت‌های تکراری، شناسه قطعه و پروفایل تصویربرداری (دوربین، مسیر، زاویه و نوردهی) را ثابت نگه دارید. این شناسه‌ها تصویرها را خودکار هم‌تراز نمی‌کنند.')}</p>
      {(source === 'image' || source === 'video') && <label className="block">{txt('Select media · 24 MiB image / 512 MiB video', 'انتخاب فایل · تصویر تا ۲۴ و ویدیو تا ۵۱۲ مگابایت')}<input key={source} className={inputClass} type="file" accept={source === 'image' ? 'image/*' : 'video/*'} onChange={e => {setFile(e.target.files[0] || null); setLocations([]); setResult(null);}} /></label>}
      {source === 'live' && <p className="text-sm">{txt('Start your camera/RTSP source in Drone Control first. This button analyzes one fresh frame; it does not start flight or a camera.', 'ابتدا دوربین یا RTSP را در کنترل پهپاد روشن کنید. این دکمه یک فریم تازه را تحلیل می‌کند؛ پرواز یا دوربین را روشن نمی‌کند.')}</p>}
      <details className="rounded-lg border p-3">
        <summary className="cursor-pointer font-medium">{txt('Optional measured yield samples', 'نمونه‌های اندازه‌گیری‌شده برای برآورد برداشت (اختیاری)')}</summary>
        <p className="text-sm my-3">{txt('Use representative ground counts and expected mature mass. Each zone gets its own scenario range, not a guaranteed forecast. Soybean seed mass is per ONE mature seed, not 1,000-seed weight.', 'از شمارش زمینی نماینده قطعه و وزن مورد انتظار در رسیدگی استفاده کنید. هر قطعه بازه سناریو دارد، نه پیش‌بینی تضمینی. وزن سویا برای یک دانه رسیده است، نه وزن هزار دانه.')}</p>
        {samples.map((sample, index) => <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3 border-t py-3" key={index}>
          {Object.keys(sample).map(key => <label key={key} className="text-sm">{sampleLabels[key]}<input type={key === 'zone' ? 'text' : 'number'} min={key === 'organs_count' ? 0 : 0.000001} step="any" className={inputClass} value={sample[key]} onChange={e => {setSamples(rows => rows.map((row,i) => i === index ? {...row,[key]:e.target.value} : row)); setResult(null);}} /></label>)}
          <button type="button" className="text-red-600" onClick={() => {setSamples(s => s.filter((_,i) => i !== index)); setResult(null);}}>{txt('Remove sample','حذف نمونه')}</button>
        </div>)}
        <button className="border rounded-lg p-2 mt-2" onClick={addSample}>{txt('Add measured zone','افزودن قطعه اندازه‌گیری‌شده')}</button>
      </details>
      <details className="rounded-lg border p-3"><summary className="cursor-pointer">{txt('Optional geolocation sidecar', 'فایل جانبی مختصات (اختیاری)')}</summary>
        <p className="text-sm my-2">{txt('Import a JSON array of frame locations for GIS export. Camera positions are not reconstructed crop coordinates. See CROP_MONITORING.md for the format.', 'آرایه JSON مختصات فریم‌ها را برای خروجی GIS وارد کنید. موقعیت دوربین مختصات بازسازی‌شده محصول نیست. قالب در CROP_MONITORING.md آمده است.')}</p>
        <input type="file" accept=".json" aria-label="Frame locations JSON" onChange={async e => {try {const f=e.target.files[0]; if (!f) return; if(f.size > 2000000) throw new Error('Sidecar exceeds 2 MB'); const data=JSON.parse(await f.text()); if(!Array.isArray(data)) throw new Error('Expected a JSON array'); setLocations(data);setResult(null);setError('');}catch(err){setLocations([]);setError(err.message);}}} />
        <span className="text-sm">{locations.length} {txt('frame locations','مختصات فریم')}</span>
      </details>
      <div className="flex flex-wrap gap-3">
        <button onClick={() => run()} disabled={!catalog} className="bg-emerald-950 text-emerald-50 rounded-xl px-5 py-3 disabled:opacity-50">{busy ? txt('Processing…','در حال پردازش…') : txt('Run monitoring','اجرای پایش')}</button>
        {source === 'video' && <button onClick={() => run(true)} disabled={!catalog || !file} className="border border-emerald-700 rounded-xl px-5 py-3 disabled:opacity-50">{txt('Prepare frames for 3D (ZIP)', 'آماده‌سازی فریم برای سه‌بعدی (ZIP)')}</button>}
      </div>
      {source === 'video' && <p className="text-xs">{txt('RGB pilot: use recorded video with a moving viewpoint and overlapping coverage. Frame export preserves resolution but cannot verify scale, overlap, GPS or calibration.', 'پایلوت RGB: ویدیوی ذخیره‌شده با حرکت دوربین و پوشش هم‌پوشان استفاده کنید. خروجی فریم وضوح را حفظ می‌کند، ولی مقیاس، هم‌پوشانی، GPS یا کالیبراسیون را تأیید نمی‌کند.')}</p>}
    </fieldset>
    {error && <p role="alert" className="mt-4 text-red-600 break-words">{error}</p>}
    {notice && <p role="status" className="mt-4 text-sm">{notice}</p>}
    {result && <div className="mt-6 space-y-4" aria-live="polite">
      <div className="grid md:grid-cols-3 gap-3">
        <div className="rounded-lg border p-4">{txt('Next observation','مشاهده بعدی')}<p className="text-xl font-bold">{result.monitoring.next_observation || txt('Capture date unknown', 'تاریخ ضبط نامشخص')}</p><p className="text-xs">{txt('Editable scouting schedule, not a universal crop threshold.','برنامه بازدید قابل تنظیم است، نه آستانه جهانی محصول.')}</p></div>
        <div className="rounded-lg border p-4">{txt('Accepted / sampled frames','فریم قابل استفاده / نمونه')}<p className="text-xl font-bold">{result.summary.accepted_frames} / {result.summary.sampled_frames}</p></div>
        <div className="rounded-lg border p-4">{txt('Validation','اعتبارسنجی')}<p className="font-bold">{txt('Field validation pending','در انتظار اعتبارسنجی مزرعه')}</p></div>
      </div>
      {result.monitoring.apple_maturity_sampling_start && <p>{txt('Start weekly maturity sampling around:','شروع بررسی هفتگی رسیدگی حدود:')} {result.monitoring.apple_maturity_sampling_start}</p>}
      <div className="overflow-x-auto"><table className="w-full text-sm text-start"><thead><tr><th className="p-2">{txt('Stage','مرحله')}</th><th className="p-2">{txt('Monitoring purpose','هدف پایش')}</th><th className="p-2">{txt('Measurements','اندازه‌گیری‌ها')}</th></tr></thead><tbody>{result.monitoring.windows.map(w => <tr key={w.stage} className={`border-t ${w.stage===stage ? 'font-bold' : ''}`}><td className="p-2">{w.label}</td><td className="p-2">{w.purpose}</td><td className="p-2">{w.measurements.join(' · ')}</td></tr>)}</tbody></table></div>
      <p className="text-sm">{result.monitoring.pest_scouting.canada_guidance}</p>
      {result.summary.accepted_frames === 0 && source !== 'plan' && <p role="status" className="text-amber-600">{txt('No usable frames. Recapture with sharper focus and even lighting.','هیچ فریم قابل استفاده‌ای نبود؛ با فوکوس و نور بهتر تصویربرداری کنید.')}</p>}
      {result.illumination && <div className="text-sm space-y-1">
        {result.illumination.median_light_support_pct != null && <p>{txt('Pixels with sufficient exposure','پیکسل‌های دارای نوردهی قابل استفاده')} · {result.illumination.median_light_support_pct}%</p>}
        <p>{result.illumination.elevation_range_deg
          ? `${txt('Solar elevation at capture','ارتفاع خورشید هنگام ثبت')} · ${result.illumination.elevation_range_deg.join(' – ')}° · ${result.illumination.solar_frames} ${txt('geotagged frames','فریم مکان‌دار')}`
          : txt('Solar angle needs capture time with UTC offset and GPS.', 'محاسبهٔ زاویهٔ خورشید به ساعت ثبت با منطقهٔ زمانی و GPS نیاز دارد.')}</p>
      </div>}
      {Object.entries(result.summary.rgb_metrics).map(([key,value]) => <p key={key} className="text-sm">{key}: {value.median} ({txt('view percentiles, not accuracy','صدک نماها، نه درصد دقت')}: {value.p10}–{value.p90})</p>)}
      <p className="text-sm">{result.frames[0]?.interpretation}</p>
      <div className="grid sm:grid-cols-2 gap-3">{(result.preview ? [{image:result.preview}] : result.previews || []).map((p,i) => <img key={i} src={`data:image/jpeg;base64,${p.image}`} alt={txt('RGB colour overlay; not a disease diagnosis','لایه رنگ RGB؛ تشخیص بیماری نیست')} className="rounded-xl w-full" />)}</div>
      <h3 className="font-bold">{txt('Yield scenarios','سناریوهای عملکرد')}</h3>
      <p className="text-sm">{result.yield_estimate.reason}</p>
      {result.yield_estimate.zones.map(z => <p key={z.zone}>{z.zone}: <strong>{z.low_kg_per_ha}–{z.high_kg_per_ha} kg/ha</strong></p>)}
      <p className="text-sm">{txt('3D scan: not reconstructed. Overlapping original photos, camera calibration and independent ground checks are still required.','اسکن سه‌بعدی: بازسازی نشده است. تصاویر اصلی هم‌پوشان، کالیبراسیون دوربین و نقاط کنترل مستقل لازم‌اند.')}</p>
      <div className="flex flex-wrap gap-3"><button className="rounded-lg border p-2" onClick={() => download(result,'json')}>{txt('Download report','دانلود گزارش')}</button><button className="rounded-lg border p-2" onClick={() => download(result.spatial,'geojson')}>{txt('Download GIS observations','دانلود مشاهدات GIS')}</button></div>
      <details><summary>{txt('Scientific sources','منابع علمی')}</summary>{Object.entries(result.monitoring.sources).map(([key,url]) => <a className="block underline text-sm" key={key} href={url} target="_blank" rel="noreferrer">{key}</a>)}</details>
    </div>}
    <MonitoringHistory darkMode={darkMode} language={language} />
  </section>;
}
