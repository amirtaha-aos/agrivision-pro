import React, { useEffect, useRef, useState } from 'react';
import { API_CONFIG } from './api/config';

export default function RealVideoSamples({ darkMode, language = 'en' }) {
  const fa = language === 'fa';
  const txt = (en, persian) => fa ? persian : en;
  const [samples, setSamples] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);
  const controller = useRef(null);
  const api = `${API_CONFIG.IMAGE_API}/api/monitoring/samples`;

  useEffect(() => {
    const ac = new AbortController();
    fetch(api, { signal: ac.signal }).then(async r => {
      if (!r.ok) throw new Error('Real-video library unavailable (8001)');
      const data = await r.json(); setSamples(data.samples.filter(sample => sample.kind !== 'image' && sample.available));
    }).catch(e => { if (e.name !== 'AbortError') setError(e.message); })
      .finally(() => { if (!ac.signal.aborted) setLoading(false); });
    return () => { ac.abort(); controller.current?.abort(); };
  }, [api]);

  async function analyze(sample, saved = false) {
    setBusy(sample.id); setError(''); setResult(null);
    controller.current = new AbortController();
    try {
      const response = await fetch(`${api}/${sample.id}/${saved ? 'report' : 'analyze'}`, {
        method: saved ? 'GET' : 'POST', signal: controller.current.signal,
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Video test failed');
      setResult({ sample, report: payload });
      setSamples(rows => rows.map(row => row.id === sample.id ? {
        ...row, last_test: { ...payload.test_evidence, summary: payload.summary },
      } : row));
    } catch (e) { if (e.name !== 'AbortError') setError(e.message); }
    finally { setBusy(''); }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(result.report, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a'); link.href = url; link.download = `${result.sample.id}-test-report.json`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const report = result?.report;
  return <section aria-label="Real farm video tests" className={`rounded-xl border p-4 mb-6 ${darkMode ? 'border-gray-600 bg-gray-900/30' : 'border-emerald-400/50 bg-emerald-50/60'}`}>
    <div className="flex flex-wrap justify-between gap-2 mb-2">
      <h3 className="text-xl font-bold">{txt('Real farm videos · try the pipeline', 'ویدیوهای واقعی مزرعه · آزمایش پردازش')}</h3>
      <span className="text-xs rounded-full px-3 py-1 bg-emerald-950 text-emerald-50">{txt('Real footage · no verified disease labels', 'تصاویر واقعی · بدون برچسب زمینی')}</span>
    </div>
    <p className="text-sm mb-4">{txt('Play, analyze, or review results from licensed farm footage. The test measures RGB and frame quality. Crop and capture details come from the sources.', 'ویدیوهای مجاز مزرعه را پخش یا تحلیل کنید و نتیجهٔ ذخیره‌شده را ببینید. آزمون شاخص‌های RGB و کیفیت فریم را می‌سنجد. مشخصات محصول و ضبط از منابع ویدیو آمده است.')}</p>
    {loading && <p role="status">{txt('Loading videos…', 'در حال بارگذاری ویدیوها…')}</p>}
    {!loading && !error && samples.length === 0 && <p>{txt('No local videos installed yet.', 'هنوز ویدیوی محلی نصب نشده است.')}</p>}
    <div className="grid md:grid-cols-2 xl:grid-cols-4 gap-4">
      {samples.map(sample => <article key={sample.id} className={`min-w-0 rounded-xl border overflow-hidden ${darkMode ? 'border-gray-600' : 'border-emerald-300'}`}>
        <video aria-label={fa ? sample.title_fa : sample.title} controls muted playsInline preload="none" poster={`${API_CONFIG.IMAGE_API}${sample.poster_url}`}
          src={`${API_CONFIG.IMAGE_API}${sample.media_url}`} className="w-full aspect-video bg-emerald-950 object-contain" />
        <div className="p-3 space-y-2">
          <h4 className="font-semibold">{fa ? sample.title_fa : sample.title}</h4>
          <p className="text-xs">{Math.round(sample.duration_seconds)} {txt('seconds', 'ثانیه')} · {sample.width}×{sample.height} · {(sample.bytes / 1024 / 1024).toFixed(1)} MiB</p>
          <p className="text-xs">{sample.country !== 'ZZ' && sample.location ? sample.location : txt('Location unknown', 'محل تصویربرداری نامشخص')}{sample.observed_on && ` · ${sample.observed_on}`}</p>
          <p className="text-xs">{sample.author} · <a className="underline" href={sample.source_url} target="_blank" rel="noreferrer">{txt('Source', 'منبع')}</a> · <a className="underline" href={sample.license_url} target="_blank" rel="noreferrer">{txt('License', 'مجوز')}</a></p>
          {sample.source_time_span_seconds && <p className="text-xs opacity-80">
            {txt('Excerpt from source', 'برش از ویدیوی منبع')} {sample.source_time_span_seconds[0]}–{sample.source_time_span_seconds[1]} {txt('seconds', 'ثانیه')}
          </p>}
          {sample.review_note && <p className="text-xs rounded-lg border border-amber-600/30 p-2">{fa ? sample.review_note_fa : sample.review_note}</p>}
          {sample.last_test && <div className="text-sm rounded-lg border border-emerald-500/40 p-2">
            <p>{txt('Last test:', 'آخرین تست:')} <strong>{sample.last_test.summary.accepted_frames}/{sample.last_test.summary.sampled_frames}</strong> {txt('usable frames', 'فریم قابل استفاده')}</p>
            <p className="text-xs">{sample.last_test.elapsed_seconds}s · {new Date(sample.last_test.tested_at).toLocaleString(fa ? 'fa-IR' : 'en-CA', { timeZone: 'Asia/Tehran' })} ({txt('Tehran', 'تهران')})</p>
            {!sample.last_test.current_code && <p className="text-xs text-amber-600">{txt('Code changed since this test; rerun for current results.', 'کد از زمان این تست تغییر کرده؛ دوباره اجرا کنید.')}</p>}
          </div>}
          <div className="flex flex-wrap gap-2">
            <a className="rounded-lg border border-emerald-600 px-3 py-2 font-semibold" href={'?view=live&sample='+encodeURIComponent(sample.id)}>{txt('Watch live inspection','تماشای پایش زنده')}</a>
            <button disabled={!!busy || !sample.available} className="bg-emerald-950 text-emerald-50 rounded-lg px-3 py-2 disabled:opacity-50" onClick={() => analyze(sample)}>
              {busy === sample.id ? txt('Processing…', 'در حال پردازش…') : txt('Analyze this video', 'تحلیل این ویدیو')}
            </button>
            {sample.last_test && <button disabled={!!busy} className="rounded-lg border px-3 py-2 disabled:opacity-50" onClick={() => analyze(sample, true)}>{txt('View last result', 'دیدن نتیجه قبلی')}</button>}
          </div>
        </div>
      </article>)}
    </div>
    {error && <p role="alert" className="text-red-600 mt-3 break-words">{error}</p>}
    {report && <div className="mt-5 rounded-xl border border-emerald-600/40 p-4 space-y-3" aria-live="polite">
      <h4 className="font-bold">{txt('Test result:', 'نتیجه تست:')} {fa ? result.sample.title_fa : result.sample.title}</h4>
      <div className="grid sm:grid-cols-3 gap-3 text-sm">
        <p>{txt('Usable / sampled', 'قابل استفاده / نمونه')}: <strong>{report.summary.accepted_frames} / {report.summary.sampled_frames}</strong></p>
        <p>{txt('Quality rejected', 'ردشده از نظر کیفیت')}: <strong>{report.summary.rejected_frames}</strong></p>
        <p>{txt('Processing time', 'زمان پردازش')}: <strong>{report.test_evidence.elapsed_seconds}s</strong></p>
      </div>
      <p className="text-sm">{txt('Failed decodes/seeks', 'خطای خواندن فریم')}: {report.source.failed_indices.length} · {txt('Sampling covers the full clip', 'نمونه‌برداری در سراسر ویدیو')}</p>
      {['green_pixel_pct', 'yellow_pixel_pct'].map(key => report.summary.rgb_metrics[key] && <p className="text-sm" key={key}>
        {key === 'green_pixel_pct' ? txt('Green pixels (median)', 'سهم پیکسل سبز (میانه)') : txt('Yellow pixels (median)', 'سهم پیکسل زرد (میانه)')}: {report.summary.rgb_metrics[key].median}%
      </p>)}
      {report.frames.some(f => !f.usable) && <p className="text-sm">{txt('Quality flags', 'دلایل رد کیفیت')}: {[...new Set(report.frames.flatMap(f => f.quality.issues))].join(' · ')}</p>}
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">{report.previews.map(preview => <figure key={preview.frame_index}>
        <img src={`data:image/jpeg;base64,${preview.image}`} alt={txt(`RGB analysis overlay, frame ${preview.frame_index}`, `لایه تحلیل RGB فریم ${preview.frame_index}`)} className="w-full rounded-lg" />
        <figcaption className="text-xs mt-1">{txt('Frame', 'فریم')} {preview.frame_index}</figcaption>
      </figure>)}</div>
      <p className="text-sm">{txt('Pest diagnosis: unknown. Yield: insufficient measured evidence. 3D reconstruction: not performed. No next-visit date is invented for undated footage.', 'تشخیص آفت: نامشخص. برداشت: شواهد اندازه‌گیری‌شده کافی نیست. بازسازی سه‌بعدی: انجام نشده. برای ویدیوی بدون تاریخ ضبط، تاریخ بازدید بعدی ساخته نمی‌شود.')}</p>
      <button className="border rounded-lg px-3 py-2" onClick={download}>{txt('Download complete test report', 'دانلود گزارش کامل تست')}</button>
    </div>}
  </section>;
}
