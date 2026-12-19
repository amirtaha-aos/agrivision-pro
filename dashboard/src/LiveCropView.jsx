import React, { useEffect, useRef, useState } from 'react';
import { API_CONFIG } from './api/config';
import CaptureQualityAlarm from './CaptureQualityAlarm';

const labels = {
  inspect_surface: ['Check surface spot', 'لکهٔ سطحی؛ بررسی شود', '#ffb84b'],
  no_visible_spot: ['No obvious spot', 'لکهٔ واضح دیده نشد', '#54e8a7'],
  insufficient_detail: ['Insufficient detail', 'جزئیات ناکافی', '#a8c9ff'],
  inspect_yellow: ['Check yellow pixels', 'زردی؛ بررسی شود', '#ffb84b'],
  mostly_green: ['Mostly green foliage', 'برگ‌ها عمدتاً سبزند', '#54e8a7'],
  green_region: ['Green leaf cluster', 'خوشهٔ برگ سبز', '#54e8a7'],
  soy_seedling: ['Seedling candidate', 'نشای احتمالی', '#54e8a7'],
};
function sampleTarget(id) {
  if (id === 'soybean-seedling-plot') return 'seedling';
  return ['apple-orchard-rows', 'soybean-growing-field'].includes(id) ? 'plant' : 'crop';
}

function waitForMedia(video, name, signal, action) {
  return new Promise((resolve, reject) => {
    const cleanup = () => {
      clearTimeout(timer);
      video.removeEventListener(name, success);
      video.removeEventListener('error', failure);
      signal.removeEventListener('abort', failure);
    };
    const success = () => { cleanup(); resolve(); };
    const failure = () => { cleanup(); reject(new Error('Cannot read this video frame.')); };
    const timer = setTimeout(failure, 10000);
    video.addEventListener(name, success, { once: true });
    video.addEventListener('error', failure, { once: true });
    signal.addEventListener('abort', failure, { once: true });
    if (signal.aborted) failure();
    else action();
  });
}

export function unpackMessage(data) {
  // Older servers send JSON with an inline base64 JPEG.
  if (typeof data === 'string') return JSON.parse(data);
  const bytes = new Uint8Array(data);
  if (bytes.length < 8) throw new Error('Incomplete inspection frame.');
  const offset = 4 + new DataView(data).getUint32(0);
  if (offset > bytes.length - 4 || bytes[offset] !== 255 || bytes[offset + 1] !== 216) {
    throw new Error('Invalid inspection image.');
  }
  const header = JSON.parse(new TextDecoder().decode(bytes.subarray(4, offset)));
  if (header.type !== 'frame') throw new Error('Invalid inspection metadata.');
  return {...header, image: new Blob([bytes.subarray(offset)], {type:'image/jpeg'})};
}

function InspectionImage({image, poster, alt}) {
  const ref = useRef(null);
  useEffect(() => {
    if (!image || typeof image === 'string') return;
    const url = URL.createObjectURL(image);
    ref.current.src = url;
    return () => URL.revokeObjectURL(url);
  }, [image]);
  const src = typeof image === 'string' ? 'data:image/jpeg;base64,' + image : image ? undefined : poster;
  return <img ref={ref} className="w-full block" alt={alt} src={src} />;
}

export default function LiveCropView({ language = 'en', darkMode }) {
  const [initialParams] = useState(() => new URLSearchParams(window.location.search));
  const initialSample = initialParams.get('sample') || 'apple-canada-okanagan';
  const requestedDetector = initialParams.get('model');
  const initialDetector = ['orchard', 'orchard-v2'].includes(requestedDetector) ? requestedDetector : 'legacy';
  const initialSoyDetector = requestedDetector === 'legacy' ? 'legacy' : 'soy-seedlings';
  const fa = language === 'fa';
  const t = (en, persian) => fa ? persian : en;
  const [verifiedAerial, setVerifiedAerial] = useState(false);
  const [samples, setSamples] = useState([]);
  const [installed, setInstalled] = useState({});
  const [source, setSource] = useState('sample');
  const [sample, setSample] = useState(initialSample);
  const [crop, setCrop] = useState('apple');
  const [target, setTarget] = useState(sampleTarget(initialSample));
  const [detail, setDetail] = useState(false);
  const [detector, setDetector] = useState(initialDetector);
  const [soyDetector, setSoyDetector] = useState(initialSoyDetector);
  const [showReference, setShowReference] = useState(initialParams.get('reference') === '1');
  const [file, setFile] = useState(null);
  const [job, setJob] = useState(null);
  const [phase, setPhase] = useState('idle');
  const [error, setError] = useState('');
  const [frame, setFrame] = useState(null);
  const [selected, setSelected] = useState(null);
  const video = useRef(null);
  const allowSampleAutoplay = useRef(true);
  const card = darkMode ? 'bg-gray-800 border-gray-700' : 'bg-emerald-50/80 border-emerald-300';
  const sampleData = samples.find(s => s.id === sample);
  const currentCrop = source === 'sample' ? sampleData?.crop : crop;
  const harvest = source === 'sample' ? sample === 'soybean-harvest' : crop === 'soy_harvest';
  const seedlingView = currentCrop === 'soybean' && target === 'seedling';
  const plantView = !harvest && ['apple', 'soybean'].includes(currentCrop) && (target === 'plant' || seedlingView);
  const tree = plantView && currentCrop === 'apple';
  const busy = phase === 'connecting' || phase === 'playing';
  const activeDetector = seedlingView ? soyDetector : currentCrop === 'apple' && !plantView ? detector : null;
  const canStart = installed[activeDetector] !== false &&
    (source === 'sample' ? sampleData?.available : source === 'file' ? !!file : true);

  useEffect(() => {
    const ac = new AbortController();
    fetch(API_CONFIG.IMAGE_API + '/api/monitoring/samples', { signal: ac.signal })
      .then(r => { if (!r.ok) throw new Error('Video library unavailable'); return r.json(); })
      .then(data => {
        if (ac.signal.aborted) return;
        setSamples(data.samples);
        const models = data.installed_detectors || {};
        setInstalled(models);
        if (!allowSampleAutoplay.current) return;
        const apple = !requestedDetector && models['orchard-v2'] ? 'orchard-v2' : initialDetector;
        const soy = initialSoyDetector;
        setDetector(apple);
        setSoyDetector(soy);
        const first = data.samples.find(s => s.id === initialSample && s.available)
          || (!initialParams.has('sample') && data.samples.find(s => s.available));
        if (!first) {
          setError('Requested sample unavailable. Choose an installed sample or your own recording.');
          return;
        }
        const view = sampleTarget(first.id);
        setSample(first.id); setTarget(view);
        // Opening a gallery link starts that recording. Live hardware always requires an explicit start.
        if (initialParams.get('view') === 'live' && initialParams.has('sample')) {
          if ((view === 'seedling' && models[soy] === false) ||
              (first.crop === 'apple' && view === 'crop' && models[apple] === false)) {
            setError('Requested model is not installed. Run start.py --install-models at the local station or select a different method.');
            return;
          }
          setPhase('connecting');
          setJob({ source: 'sample', sample: first.id, crop: first.crop, view,
            detector: view === 'seedling' ? soy : apple });
        }
      }).catch(e => { if (!ac.signal.aborted) setError(e.message); });
    return () => ac.abort();
  }, [initialParams, initialSample, requestedDetector, initialDetector, initialSoyDetector]);

  useEffect(() => {
    if (!job) return undefined;
    let socket, timer, timeout, localUrl, lastSent, stamp = 0, finished = false;
    const reader = video.current;
    const ac = new AbortController();
    const active = () => !ac.signal.aborted;
    const fail = (reason) => {
      if (!active() || finished) return;
      finished = true;
      setError(reason); setPhase('error'); setJob(null);
    };
    const prepare = async () => {
      const canvas = document.createElement('canvas');
      if (job.source === 'file') {
        localUrl = URL.createObjectURL(job.file);
        await waitForMedia(reader, 'loadeddata', ac.signal, () => { reader.src = localUrl; reader.load(); });
        if (!Number.isFinite(reader.duration) || !reader.videoWidth) throw new Error('Video duration or dimensions unavailable.');
        const scale = Math.min(1, 1920/Math.max(reader.videoWidth, reader.videoHeight));
        canvas.width = Math.round(reader.videoWidth*scale); canvas.height = Math.round(reader.videoHeight*scale);
      }
      if (!active()) return;
      const endpoint = new URL('/ws/crop-live', API_CONFIG.IMAGE_API);
      endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
      socket = new WebSocket(endpoint.href);
      socket.binaryType = 'arraybuffer';
      const expectReply = () => {
        clearTimeout(timeout);
        timeout = setTimeout(() => fail('Image processor timed out. Start inspection again.'), 45000);
      };
      expectReply();
      socket.onopen = () => { if (active()) socket.send(JSON.stringify({transport:'jpeg-v1',source:job.source, sample:job.sample, crop:job.crop, view:job.view || 'crop', detail:!!job.detail, detector:job.detector, aerial_confirmed:job.verifiedAerial})); };
      const requestFrame = async () => {
        if (!active() || socket.readyState !== WebSocket.OPEN) return;
        try {
          expectReply();
          lastSent = performance.now();
          if (job.source !== 'file') { socket.send('next'); return; }
          if (stamp >= reader.duration) { finished = true; setPhase('ended'); setJob(null); return; }
          if (stamp > 0) await waitForMedia(reader, 'seeked', ac.signal, () => { reader.currentTime = stamp; });
          canvas.getContext('2d').drawImage(reader,0,0,canvas.width,canvas.height);
          const blob = await new Promise(resolve => canvas.toBlob(resolve,'image/jpeg',.88));
          if (!blob) throw new Error('Browser could not encode this frame.');
          if (active()) socket.send(blob);
        } catch (e) { fail(e.message); }
      };
      socket.onmessage = e => {
        if (!active()) return;
        try {
          clearTimeout(timeout);
          const data = unpackMessage(e.data);
          if (data.type === 'ready') { requestFrame(); return; }
          if (data.type === 'error') { fail(data.message); return; }
          if (data.type === 'end') { finished = true; setPhase('ended'); setJob(null); return; }
          if (data.type !== 'frame') throw new Error('Unexpected live response');
          setFrame({...data, seconds:data.seconds ?? stamp}); setPhase('playing');
          stamp += 1/6;
          timer = setTimeout(requestFrame, Math.max(0, 1000/6 - (performance.now()-lastSent)));
        } catch (err) { fail(err.message); }
      };
      socket.onerror = () => fail('Connection to the image processor failed.');
      socket.onclose = () => { if (!finished) fail('Live connection ended. Start inspection again to reset tracking.'); };
    };
    prepare().catch(e => fail(e.message));
    return () => {
      ac.abort(); clearTimeout(timer); clearTimeout(timeout);
      if (socket) { socket.onclose = null; socket.onerror = null; socket.onmessage = null; socket.close(); }
      if (localUrl) { reader.removeAttribute('src'); reader.load(); URL.revokeObjectURL(localUrl); }
    };
  }, [job]);

  function reset() {
    allowSampleAutoplay.current = false;
    setJob(null); setFrame(null); setSelected(null); setError(''); setPhase('idle');
  }
  function start() {
    allowSampleAutoplay.current = false;
    setFrame(null); setSelected(null); setError(''); setPhase('connecting');
    const view = crop === 'soy_harvest' ? 'harvest' : seedlingView ? 'seedling' : plantView ? 'plant' : 'crop';
    setJob({source, sample, crop:crop === 'soy_harvest' ? 'soybean' : crop, view, file, detail, verifiedAerial,
      detector: seedlingView ? soyDetector : detector});
  }
  const object = frame?.objects.find(o => o.id === selected) || frame?.objects[0];
  const phaseLabel = {
    idle:t('Ready','آماده'), connecting:t('Preparing first frame…','در حال آماده‌سازی اولین فریم…'),
    playing:t('Processing','در حال پردازش'), ended:frame?.still ? t('Photo analyzed','عکس تحلیل شد') : t('End of recording','پایان ویدیو'),
    stopped:t('Stopped','متوقف شد'), error:t('Stream interrupted','پردازش متوقف شد'),
  }[phase];
  const control = 'rounded-lg border border-emerald-500/50 px-3 py-2 max-w-full bg-transparent';
  const poster = !frame && source === 'sample' && sampleData ? API_CONFIG.IMAGE_API + sampleData.poster_url : null;
  const regions = frame?.mode === 'soy_regions' || (!frame && currentCrop === 'soybean' && (source !== 'sample' || sample !== 'soybean-harvest'));
  const countable = frame ? frame.mode !== 'field_rgb' : currentCrop === 'apple' || regions;
  return <main dir={fa ? 'rtl' : 'ltr'} className="max-w-7xl mx-auto p-3 sm:p-6">
    <section className={'rounded-2xl border p-4 sm:p-6 ' + card}>
      <h2 className="text-2xl font-bold mb-4">{t('Live crop inspection','پایش زنده محصول')}</h2>
      <div className="flex flex-wrap gap-3 items-end mb-4">
        <label className="grid text-sm gap-1">{t('Video source','منبع تصویر')}
          <select className={control} value={source} onChange={e=>{reset();setSource(e.target.value);setVerifiedAerial(false);}}>
            <option value="sample">{t('Farm media library','تصاویر و ویدیوهای مزرعه')}</option>
            <option value="file">{t('My recording','ویدیوی مزرعه من')}</option>
            <option value="camera">{t('Connected drone camera','دوربین متصل پهپاد')}</option>
          </select>
        </label>
        {source === 'sample' ? <label className="grid text-sm gap-1">{t('Farm sample','نمونهٔ مزرعه')}
          <select className={control} value={sample} onChange={e=>{reset();setSample(e.target.value);setTarget(sampleTarget(e.target.value));}}>
            {samples.map(s=><option key={s.id} value={s.id} disabled={!s.available}>{fa ? s.title_fa : s.title}</option>)}
          </select></label> : <label className="grid text-sm gap-1">{t('Crop / scene','محصول / صحنه')}
          <select className={control} value={crop} onChange={e=>{reset();setCrop(e.target.value);setTarget(e.target.value === 'soybean' ? 'plant' : 'crop');}}>
            <option value="apple">{t('Apple orchard','باغ سیب')}</option>
            <option value="soybean">{t('Growing soybean','مزرعه سویای در حال رشد')}</option>
            <option value="soy_harvest">{t('Soybean harvest','برداشت سویا')}</option>
            <option value="other">{t('Other field · RGB cover','سایر مزارع · پوشش رنگی')}</option>
          </select></label>}
        {source === 'file' && <label className="grid text-sm gap-1">{t('Select video','انتخاب ویدیو')}
          <input type="file" accept="video/*" className={control} onChange={e=>{reset();setFile(e.target.files[0] || null);setVerifiedAerial(false);}} /></label>}
        {!harvest && ['apple','soybean'].includes(currentCrop) && <label className="grid text-sm gap-1">{t('Inspection target','موضوع پایش')}
          <select className={control} value={target} onChange={e=>{reset();setTarget(e.target.value);}}>
            <option value="crop">{currentCrop === 'apple' ? t('Apple fruit','میوهٔ سیب') : t('Separated leaf clusters','خوشه‌های مجزای برگ')}</option>
            <option value="plant">{currentCrop === 'apple' ? t('Tree crowns','تاج درختان') : t('Soybean plants','بوته‌های سویا')}</option>
            {currentCrop === 'soybean' && <option value="seedling">{t('Overhead soybean seedlings','نشای سویا از نمای عمودی')}</option>}
          </select></label>}
        {seedlingView && <label className="grid text-sm gap-1">{t('Soybean model','مدل سویا')}
          <select className={control} value={soyDetector} onChange={e=>{reset();setSoyDetector(e.target.value);}}>
            <option value="soy-seedlings" disabled={installed['soy-seedlings'] === false}>{t('AgriVision · soybean seedlings','اگری‌ویژن · تشخیص نشای سویا')}</option>
            <option value="legacy">{t('Previous foliage method','روش قبلی پوشش گیاهی')}</option>
          </select></label>}
        {currentCrop === 'apple' && !plantView && <label className="grid text-sm gap-1">{t('Apple model','مدل سیب')}
          <select className={control} value={detector} onChange={e=>{reset();setDetector(e.target.value);}}>
            <option value="legacy">{t('Previous detector','مدل قبلی')}</option>
            <option value="orchard" disabled={installed['orchard'] === false}>{t('AgriVision v1 · orchard detector','اگری‌ویژن نسخهٔ اول')}</option>
            <option value="orchard-v2" disabled={installed['orchard-v2'] === false}>{t('AgriVision v2 · motion tracking','اگری‌ویژن نسخهٔ دوم · رهگیری حرکت')}</option>
          </select></label>}
        {currentCrop === 'apple' && !plantView && <label className="grid text-sm gap-1">{t('Apple detection','تشخیص سیب')}
          <select className={control} value={detail?'detail':'fast'} onChange={e=>{reset();setDetail(e.target.value==='detail');}}>
            <option value="fast">{t('Fast view','نمای سریع')}</option>
            <option value="detail">{t('Detailed inspection · slower','بازرسی دقیق‌تر · کندتر')}</option>
          </select></label>}
        {source !== 'sample' && plantView && currentCrop === 'soybean' && <label className="text-sm">
          <input type="checkbox" checked={verifiedAerial} onChange={e=>{reset();setVerifiedAerial(e.target.checked);}} />
          {' '}{seedlingView
            ? t('Confirm a low, overhead view of separated seedlings','نمای عمودی نزدیک و نشاهای مجزا را تأیید کن')
            : t('Confirm vertical soybean UAV view','تأیید نمای عمودی پهپاد از سویا')}
        </label>}
        {busy ? <button className="rounded-lg px-5 py-2 bg-emerald-950 text-emerald-50" onClick={()=>{setJob(null);setPhase('stopped');}}>{t('Stop','توقف')}</button>
          : <button disabled={!canStart} className="rounded-lg px-5 py-2 bg-emerald-950 text-emerald-50 disabled:opacity-50" onClick={start}>{t('Start inspection','شروع پایش')}</button>}
      </div>
      {source === 'camera' && <p className="text-sm mb-3">{t('First connect a camera or RTSP feed in Drone Control.','ابتدا دوربین یا RTSP را در بخش کنترل پهپاد متصل کنید.')}</p>}
      {!error && installed[activeDetector] === false &&
        <p role="alert" className="mb-3">Selected model is not installed. Run start.py --install-models at the local station or select a different method.</p>}
      {error && <p role="alert" className="mb-3 text-red-600">{error}</p>}
      <div className="grid lg:grid-cols-[minmax(0,3fr)_minmax(220px,1fr)] gap-4">
        <div className="relative rounded-xl overflow-hidden bg-emerald-950 flex items-center justify-center min-h-[180px]">
          {frame || poster ? <div className="relative leading-none" style={{width:'100%', maxWidth:frame ? `min(100%, calc(66vh * ${frame.width/frame.height}))` : undefined}}>
            <InspectionImage alt={t('Crop inspection frame','فریم پایش محصول')} image={frame?.image} poster={poster} />
            {showReference && frame?.reference_boxes?.map(({ id, box: [x1, y1, x2, y2] }) =>
              <span key={id} aria-hidden="true" className="pointer-events-none absolute border-2 border-dashed border-fuchsia-300"
                style={{left:x1*100+'%', top:y1*100+'%', width:(x2-x1)*100+'%', height:(y2-y1)*100+'%'}} />
            )}
            {frame?.objects.map(o => {
              const [x1,y1,x2,y2] = o.box, label = labels[o.appearance];
              return <button key={o.id} onClick={()=>setSelected(o.id)} title={'#'+o.id+' · '+label[fa?1:0]}
                aria-label={'#'+o.id+' '+label[fa?1:0]} style={{position:'absolute', left:x1*100+'%', top:y1*100+'%', width:(x2-x1)*100+'%', height:(y2-y1)*100+'%', border:'2px '+(o.confirmed?'solid ':'dashed ')+label[2], outline:o.id===selected?'2px solid white':'none'}}>
                {(!frame.still || o.id === object?.id) && <span dir="ltr" style={{position:'absolute',bottom:'100%',left:-2,font:'bold 10px/1.2 monospace',color:'#082218',background:label[2],whiteSpace:'nowrap',padding:'0 2px'}}>#{o.id}</span>}
              </button>;
            })}
          </div> : <p className="text-emerald-100">{t('Waiting for video','در انتظار تصویر')}</p>}
        </div>
        <aside className="space-y-3">
          {frame?.research_prediction && <div className="text-sm border-b pb-2">
            <p>{({
              review_candidate: t('Research model · candidate for field review','مدل پژوهشی · مورد پیشنهادی برای بازدید'),
              low_observed_concern: t('Research model · low observed concern','مدل پژوهشی · علائم مشاهده‌شده کم'),
              uncertain: t('Disease result uncertain','نتیجهٔ بیماری نامطمئن است'),
              insufficient_detail: t('Image detail insufficient for disease assessment','جزئیات تصویر برای ارزیابی بیماری کافی نیست'),
              model_unavailable: t('Disease model unavailable','مدل بیماری در دسترس نیست'),
              outside_training_domain: t('Disease model does not cover this view','این نما خارج از دامنهٔ مدل بیماری است'),
            })[frame.research_prediction.status]}</p>
            {frame.research_prediction.status === 'review_candidate' && <p>{frame.research_prediction.label} · {frame.research_prediction.score}</p>}
          </div>}
          {source === 'sample' && (sampleData?.fruit_reference_available || sampleData?.plant_reference_available) && <p className="text-xs">
            <a className="underline" href={sampleData.source_url} target="_blank" rel="noreferrer">{sampleData.source_name || 'APPLE MOTS'}</a>
            {' · '}{sampleData.author}{' · '}{sampleData.license}
          </p>}
          {source === 'sample' && !sampleData?.fruit_reference_available && !sampleData?.plant_reference_available && <p className="text-xs">{t('Sample footage · no verified disease or plant-count labels','ویدیوی نمونه · بدون برچسب تأییدشدهٔ بیماری یا تعداد گیاه')}</p>}
          <div className="flex justify-between text-sm"><span role="status">{phaseLabel}</span><span dir="ltr">{frame?.still ? t('UAV photo','عکس پهپاد') : frame ? frame.seconds.toFixed(1)+' s' : '—'}</span></div>
          {!frame?.still && <CaptureQualityAlarm quality={phase === 'playing' ? frame?.quality : null} fa={fa} />}
          {frame?.analysis_skipped && <p className="text-sm">{t('Frame analysis skipped due to capture quality.','به‌خاطر کیفیت ثبت، این فریم تحلیل نشد.')}</p>}
          {frame?.seedling_view_required && <p role="alert" className="text-sm">{t('Seedling counting needs a close overhead view with distinct seedlings.','شمارش نشا به نمای عمودی نزدیک با بوته‌های مجزا نیاز دارد.')}</p>}
          {countable && <div className={frame?.still ? 'grid gap-2' : 'grid grid-cols-2 gap-2'}>
            <div className="p-3 rounded-lg border border-emerald-500/40"><p className="text-xs">{seedlingView ? t('Seedlings detected','نشاهای تشخیص‌داده‌شده') : plantView ? (tree ? t('Candidate tree crowns','تاج‌های احتمالی درخت') : t('Candidate plants','بوته‌های احتمالی')) : regions?t('Leaf clusters in frame','خوشهٔ برگ در فریم'):t('Apples in frame','سیب در فریم')}</p><strong className="text-2xl">{frame?.visible ?? '—'}</strong></div>
            {!frame?.still && <div className="p-3 rounded-lg border border-emerald-500/40"><p className="text-xs">{seedlingView ? t('Experimental track count','شمارش آزمایشی شناسه‌ها') : t('Tracks counted','شناسهٔ شمارش‌شده')}</p><strong className="text-2xl">{frame?.total ?? '—'}</strong></div>}
          </div>}
          {frame?.reference_visible != null && <div className="space-y-1 text-sm">
            <p>{frame.mode === 'soy_seedlings'
              ? t('Reference · labelled seedlings','مرجع · نشاهای برچسب‌خورده')
              : t('Reference · labelled fruit in this frame','مرجع · میوهٔ برچسب‌خورده در این فریم')} <strong>{frame.reference_visible}</strong></p>
            {frame.reference_unique != null && <p>{t('Reference · unique fruit so far','مرجع · میوهٔ یکتا تا این فریم')} <strong>{frame.reference_unique}</strong></p>}
            {frame.reference_boxes && <label className="flex items-center gap-2">
              <input type="checkbox" checked={showReference} onChange={e=>setShowReference(e.target.checked)} />
              {t('Show reference boxes','نمایش کادرهای مرجع')}
            </label>}
          </div>}
          {frame?.mode === 'soy_seedlings' && frame.detector === 'soy-seedlings' && !frame.seedling_view_required &&
            <p className="text-xs">{t('AgriVision · experimental overhead seedling detector','اگری‌ویژن · مدل آزمایشی تشخیص نشا از بالا')}</p>}
          {frame?.detector === 'orchard-v2' && <p className="text-xs">{t('AgriVision v2 · motion-compensated tracks','اگری‌ویژن نسخهٔ دوم · رهگیری با جبران حرکت دوربین')}</p>}
          {frame?.detector === 'orchard' && <p className="text-xs">{t('AgriVision orchard model · experimental fruit count','مدل باغ اگری‌ویژن · شمارش آزمایشی میوه')}</p>}
          {frame?.metrics && <p className="text-sm">{t('Green pixels','پیکسل سبز')} {frame.metrics.green}% · {t('Yellow','زرد')} {frame.metrics.yellow}%</p>}
          {frame?.mode === 'apple' && !frame.analysis_skipped && <div className="text-sm space-y-1">{['no_visible_spot','inspect_surface','insufficient_detail'].map(s=><p key={s}><span style={{color:labels[s][2],background:'#16372d',padding:'0 4px'}}>■</span> {labels[s][fa?1:0]} · {frame.objects.filter(o=>o.appearance===s).length}</p>)}</div>}
          {object && <div className="border-t pt-3 text-sm"><label>{t('Inspect a box','بررسی یک کادر')}
            <select className={control+' block mt-1'} value={object.id} onChange={e=>setSelected(Number(e.target.value))}>{frame.objects.map(o=><option value={o.id} key={o.id}>#{o.id} · {labels[o.appearance][fa?1:0]}</option>)}</select></label>
            {plantView && object.yellow_percent != null && <p>{t('Yellow share of measured foliage','سهم زردی در برگ‌های اندازه‌گیری‌شده')} {object.yellow_percent}%</p>}
            {object.confidence != null && <p className="mt-1">{seedlingView ? t('Seedling detection score','امتیاز تشخیص نشا') : t('Apple detection score','امتیاز تشخیص سیب')} {object.confidence.toFixed(2)}</p>}</div>}
          {frame?.visible === 0 && <p className="text-sm">{seedlingView ? t('No distinct seedlings detected.','نشای مجزایی تشخیص داده نشد.') : plantView ? t('No distinct crown in this frame.','در این فریم تاج یا بوتهٔ مجزایی تشخیص داده نشد.') : regions ? t('No separated leaf clusters in this frame.','خوشهٔ برگ مجزایی در این فریم پیدا نشد.') : t('No identifiable apples in this frame. A closer side view helps.','سیب قابل تشخیصی در این فریم پیدا نشد. نمای نزدیک از کنار مناسب‌تر است.')}</p>}
        </aside>
      </div>
      <p className="mt-4 text-sm">{seedlingView
        ? t('This model counts visible seedlings in a close overhead view. Overlapping canopy limits individual counts.', 'این مدل نشاهای قابل‌دیدن را در نمای عمودی نزدیک می‌شمارد. پوشش هم‌پوشان شمارش تک‌بوته را محدود می‌کند.')
        : plantView
        ? t('Boxes mark estimated plant crowns. Select a box to inspect visible foliage. Touching plants can merge, and a single crown can split. Yellowing may reflect maturity or lighting. Confirm suspected stress in the field.', 'کادرها تاج احتمالی هر درخت یا بوته را نشان می‌دهند. برای بررسی برگ‌ها روی کادر بزن. دو تاج چسبیده ممکن است یکی دیده شوند یا یک تاج چند کادر بگیرد. زردی می‌تواند از رسیدگی یا نور باشد. علت تنش را در مزرعه بررسی کن.')
        : currentCrop === 'apple'
        ? t('Boxes mark candidate apples. Colour describes visible surface cues. Shadows can resemble spots, and small or blurred fruit receives “Insufficient detail”. Confirm suspected damage in the orchard.', 'کادرها سیب‌های احتمالی را مشخص می‌کنند. رنگ کادر نشانه‌های سطح میوه را نشان می‌دهد. سایه ممکن است شبیه لکه باشد. برای میوهٔ کوچک یا تار، جزئیات ناکافی ثبت می‌شود.')
        : currentCrop === 'soybean' && !harvest
        ? t('Soybean tracking follows separated green leaf clusters. Overlapping plants, weeds and machinery limit plant counts.', 'در سویا، خوشه‌های مجزای برگ سبز دنبال می‌شوند. هم‌پوشانی بوته‌ها، علف هرز و ماشین‌آلات شمارش بوته را محدود می‌کنند.')
        : t('This view measures the share of green and yellow pixels. Shadows, soil and sky can affect the result.', 'این نما سهم پیکسل‌های سبز و زرد را اندازه می‌گیرد. سایه، خاک و آسمان می‌توانند روی نتیجه اثر بگذارند.')}</p>
      {countable && !frame?.still && <p className="text-xs mt-1">{['orchard-v2','soy-seedlings'].includes(frame?.detector)
        ? t('Five observations confirm a track. A briefly hidden object can recover its ID. Replay resets the count.', 'پنج مشاهده شناسه را تأیید می‌کند. سوژهٔ موقتاً پنهان می‌تواند همان شناسه را بازیابی کند. پخش دوباره شمارش را از صفر شروع می‌کند.')
        : t('Two consecutive sightings confirm a track. Re-entering the view can create a new ID. Starting again resets this session’s count.', 'دو مشاهدهٔ پی‌درپی یک شناسه را تأیید می‌کند. بازگشت همان جسم به تصویر می‌تواند شناسهٔ تازه بسازد. با شروع مجدد، شمارنده از صفر آغاز می‌شود.')}</p>}
      <video ref={video} hidden muted playsInline preload="auto" />
    </section>
  </main>;
}
