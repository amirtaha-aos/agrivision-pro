import React, { useEffect, useRef, useState } from 'react';
import { API_CONFIG } from './api/config';

export default function MonitoringHistory({ darkMode, language }) {
  const txt = (en, fa) => language === 'fa' ? fa : en;
  const [reports, setReports] = useState([]);
  const [baseline, setBaseline] = useState(null);
  const [current, setCurrent] = useState(null);
  const [confirmed, setConfirmed] = useState(false);
  const [threshold, setThreshold] = useState('10');
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const controller = useRef(null);
  useEffect(() => () => controller.current?.abort(), []);
  const inputClass = `block w-full rounded-lg border p-2 mt-1 ${darkMode ? 'bg-gray-700 border-gray-600' : 'bg-emerald-50/80 border-emerald-200'}`;

  async function readReports(files, setter) {
    setter(null); setResult(null); setError(''); setConfirmed(false);
    try {
      const list = Array.from(files);
      if (!list.length) return;
      if (list.length > 20 || list.reduce((n, f) => n + f.size, 0) > 8 * 1024 * 1024) {
        throw new Error(txt('Use at most 20 reports and 8 MiB total.', 'حداکثر ۲۰ گزارش با مجموع حجم ۸ مگابایت انتخاب کنید.'));
      }
      const loaded = await Promise.all(list.map(async f => {
        const data = JSON.parse(await f.text());
        if (data.version !== '1.1' || !data.context || !Array.isArray(data.frames) || !data.frames.length) {
          throw new Error(txt('Select a new monitoring report with analyzed frames (version 1.1). Planning-only and merged reports cannot be used here.', 'گزارش جدید پایش دارای فریم تحلیل‌شده (نسخه ۱٫۱) انتخاب کنید؛ گزارش صرفاً برنامه‌ریزی یا گزارش تجمیعی قابل استفاده نیست.'));
        }
        // Preview images and display summaries are not needed by these endpoints.
        return { version: data.version, context: data.context, frames: data.frames };
      }));
      setter(loaded);
    } catch (e) { setError(e.message); }
  }

  async function submit(kind) {
    setBusy(true); setError(''); setResult(null);
    controller.current = new AbortController();
    try {
      const payload = kind === 'merge' ? { reports } : {
        baseline: baseline[0], current: current[0], comparable_capture_confirmed: confirmed,
        change_threshold_pp: Number(threshold),
      };
      const response = await fetch(`${API_CONFIG.IMAGE_API}/api/monitoring/${kind}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload), signal: controller.current.signal,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : data.detail?.map(e => `${e.loc.join('.')}: ${e.msg}`).join('; ') || 'Request failed');
      setResult(data);
    } catch (e) { if (e.name !== 'AbortError') setError(e.message); }
    finally { setBusy(false); }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a'); link.href = url; link.download = `monitoring-history-${Date.now()}.json`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const statusLabels = {
    observations_merged: txt('Observations merged', 'مشاهدات تجمیع شد'),
    ground_inspection_suggested: txt('Ground inspection suggested', 'بازدید زمینی پیشنهاد می‌شود'),
    maturity_review: txt('Review maturity and local damage', 'رسیدگی و آسیب موضعی را بررسی کنید'),
    no_threshold_crossing: txt('No threshold crossing · continue scouting', 'آستانه رد نشده؛ پایش ادامه یابد'),
    capture_confirmation_required: txt('Comparable capture needs confirmation', 'همسان بودن تصویربرداری باید تأیید شود'),
    insufficient_quality: txt('Usable images required in both visits', 'هر دو نوبت به تصویر قابل استفاده نیاز دارند'),
  };
  return <details className="mt-6 rounded-xl border border-emerald-600/30 p-4">
    <summary className="font-bold cursor-pointer">{txt('Multi-drone reports & repeat visits', 'گزارش‌های چند پهپاد و مقایسه نوبت‌های پایش')}</summary>
    <p className="text-sm my-3">{txt('Save monitoring reports with field, plot, mission, drone and capture-profile IDs. Merge observations from the same day, or compare two visits to the same plot. This does not control drone flight.', 'گزارش پایش را با شناسه مزرعه، قطعه، مأموریت، پهپاد و پروفایل تصویربرداری ذخیره کنید. مشاهدات یک روز را تجمیع یا دو نوبت یک قطعه را مقایسه کنید. این بخش کنترل پرواز پهپاد نیست.')}</p>
    <fieldset disabled={busy} className="grid md:grid-cols-2 gap-5">
      <div className="space-y-3">
        <h3 className="font-semibold">{txt('Merge same-day observations', 'تجمیع مشاهدات یک روز')}</h3>
        <label className="block text-sm">{txt('Monitoring reports (2–20 JSON files)', 'گزارش‌های پایش (۲ تا ۲۰ فایل JSON)')}<input type="file" accept=".json" multiple className={inputClass} onChange={e => readReports(e.target.files, setReports)} /></label>
        <p className="text-sm">{reports?.length || 0} {txt('reports selected', 'گزارش انتخاب شده')}</p>
        <button onClick={() => submit('merge')} disabled={!reports || reports.length < 2} className="rounded-lg bg-emerald-950 text-emerald-50 px-4 py-2 disabled:opacity-50">{txt('Merge reports', 'تجمیع گزارش‌ها')}</button>
      </div>
      <div className="space-y-3">
        <h3 className="font-semibold">{txt('Compare repeat visits', 'مقایسه دو نوبت پایش')}</h3>
        <label className="block text-sm">{txt('Earlier report', 'گزارش نوبت قبل')}<input type="file" accept=".json" className={inputClass} onChange={e => readReports(e.target.files, setBaseline)} /></label>
        <label className="block text-sm">{txt('Later report', 'گزارش نوبت جدید')}<input type="file" accept=".json" className={inputClass} onChange={e => readReports(e.target.files, setCurrent)} /></label>
        <label className="block text-sm">{txt('Colour-change threshold (percentage points)', 'آستانه تغییر سهم رنگ (واحد درصد)')}<input className={inputClass} type="number" min="0.1" max="100" step="0.1" value={threshold} onChange={e => {setThreshold(e.target.value); setResult(null);}} /></label>
        <label className="flex gap-2 text-sm items-start"><input type="checkbox" className="mt-1" checked={confirmed} onChange={e => {setConfirmed(e.target.checked);setResult(null);}} />{txt('I checked that both visits cover the same ground footprint and use comparable camera view, exposure and illumination.', 'بررسی کرده‌ام که محدوده زمینی، زاویه دوربین، نوردهی و روشنایی در هر دو نوبت قابل مقایسه‌اند.')}</label>
        <button onClick={() => submit('compare')} disabled={!baseline || !current || !threshold} className="rounded-lg bg-emerald-950 text-emerald-50 px-4 py-2 disabled:opacity-50">{txt('Compare visits', 'مقایسه نوبت‌ها')}</button>
      </div>
    </fieldset>
    {busy && <p role="status" className="mt-3">{txt('Processing reports…', 'در حال پردازش گزارش‌ها…')}</p>}
    {error && <p role="alert" className="text-red-600 mt-3 break-words">{error}</p>}
    {result && <div className="mt-4 space-y-3" aria-live="polite">
      <h3 className="font-bold">{statusLabels[result.status] || result.status}</h3>
      {result.status === 'observations_merged' ? <>
        <p>{result.unique_image_views} {txt('unique image views;', 'نمای تصویر یکتا؛')} {result.duplicate_image_views_removed} {txt('exact duplicates removed.', 'تصویر کاملاً تکراری حذف شد.')}</p>
        {result.groups.map((g, i) => <p key={i} className="text-sm">{g.plot_id} · {g.acquisition_profile} · {g.view}: {g.summary.accepted_frames} / {g.summary.sampled_frames} {txt('usable frames', 'فریم قابل استفاده')}</p>)}
        <p className="text-sm">{txt('Different views can contain the same plants. Plant counts, field yield and a 3D mesh have not been inferred.', 'نماهای مختلف ممکن است همان گیاهان را نشان دهند. تعداد گیاه، عملکرد کل مزرعه و مدل سه‌بعدی از این تجمیع به دست نمی‌آید.')}</p>
      </> : <>
        <p className="text-sm">{result.action}</p>
        {Object.entries(result.changes).map(([key, value]) => <p className="text-sm" key={key}>{key}: {value > 0 ? '+' : ''}{value}</p>)}
        <p className="text-sm">{txt('Colour changes do not identify a pest. The threshold is a screening setting, not field-validated accuracy.', 'تغییر رنگ، نوع آفت را مشخص نمی‌کند. آستانه صرفاً تنظیم بررسی اولیه است و اعتبارسنجی مزرعه ندارد.')}</p>
      </>}
      <button onClick={download} className="border rounded-lg p-2">{txt('Download result', 'دانلود نتیجه')}</button>
    </div>}
  </details>;
}
