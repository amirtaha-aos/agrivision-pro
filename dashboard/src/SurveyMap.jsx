import React, {useEffect, useMemo, useRef, useState} from 'react';

const IMAGE_SERVICE = 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer';
const WIDTH = 768;
const HEIGHT = 480;
const METRES = 6378137;
const COLORS = ['#51edb2', '#ffd16c', '#b6a8ff', '#61cdfa', '#fd99a4'];

function mercator(lat, lon) {
  const radians = Math.PI / 180;
  return [METRES * lon * radians, METRES * Math.log(Math.tan(Math.PI / 4 + lat * radians / 2))];
}

function frame(boundary) {
  const xy = boundary.map(p => mercator(p.lat,p.lon));
  const xs = xy.map(p => p[0]);
  const ys = xy.map(p => p[1]);
  const centerX = (Math.min(...xs) + Math.max(...xs))/2;
  const centerY = (Math.min(...ys) + Math.max(...ys))/2;
  const scale = 1.2 * Math.max((Math.max(...xs) - Math.min(...xs))/WIDTH,
                               (Math.max(...ys) - Math.min(...ys))/HEIGHT);
  const xMin = centerX-scale*WIDTH/2;
  const yMax = centerY+scale*HEIGHT/2;
  return {
    bbox: [xMin, yMax-scale*HEIGHT, xMin+scale*WIDTH, yMax],
    project(lat,lon) {
      const [x,y] = mercator(lat,lon);
      return [(x-xMin)/scale,(yMax-y)/scale];
    },
  };
}

export default function SurveyMap({plan, field, fa, allowReplay = true, completedSections}) {
  const t = (en, per) => fa ? per : en;
  const canvas = useRef(null);
  const bounds = useMemo(() => frame(plan.boundary), [plan.boundary]);
  const [imageStatus, setImageStatus] = useState('loading');
  const [recordings, setRecordings] = useState(null);
  const [view, setView] = useState('all');
  const [play, setPlay] = useState(false);
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    if (!field || !allowReplay) return;
    const controller = new AbortController();
    async function refresh() {
      try {
        const response = await fetch('/survey-replays/'+field.id+'.json', {signal: controller.signal, cache:'no-store'});
        if (response.ok && response.headers.get('content-type')?.includes('application/json')) {
          const result = await response.json();
          if (!controller.signal.aborted) setRecordings(result);
        }
      } catch {
        // The plan remains available independently of simulator recordings.
      }
    }
    refresh();
    const timer = setInterval(refresh, 6000);
    return () => {controller.abort(); clearInterval(timer);};
  }, [field, allowReplay]);

  const entries = useMemo(() => {
    if (!recordings || view === 'all') return [];
    if (view === 'low') {
      const early = recordings.early_return;
      return early ? [
        {name:'return', trace:early.return.trace},
        ...early.resumed_sorties.map(s => ({name:'resume '+s.sortie, trace:s.trace})),
      ] : [];
    }
    const selected = recordings.sorties.find(s => String(s.sortie) === view);
    return selected ? [{name:view,trace:selected.trace}] : [];
  }, [recordings, view]);
  const replay = useMemo(() => {
    let time = 0;
    return entries.flatMap(entry => {
      const start = time;
      time += entry.trace.at(-1)[0] + 2500;
      return entry.trace.map(p => ({
        time:start+p[0],position:p.slice(1,3),alt:p[3],battery:p[4],phase:entry.name,
      }));
    });
  }, [entries]);
  const duration = replay.at(-1)?.time || 0;
  const current = replay.findLast(p=>p.time<=offset) || replay[0];

  useEffect(()=>{
    if (!play || duration === 0) return;
    const timer = setInterval(() => setOffset(time => Math.min(duration, time+750)), 75);
    return () => clearInterval(timer);
  }, [duration, play]);
  useEffect(() => {if (offset >= duration) setPlay(false);}, [offset, duration]);

  useEffect(() => {
    const ctx = canvas.current.getContext('2d');
    ctx.clearRect(0,0,WIDTH,HEIGHT);
    ctx.lineJoin='round';
    ctx.lineCap='round';
    const project = p => bounds.project(p.lat,p.lon);
    function path(points, color, width, close=false) {
      if (!points.length) return;
      ctx.beginPath();
      points.forEach(([x,y],i)=> i ? ctx.lineTo(x,y) : ctx.moveTo(x,y));
      if (close) ctx.closePath();
      ctx.strokeStyle = '#081a13';
      ctx.lineWidth = width+2.5;
      ctx.stroke();
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.stroke();
    }
    path(plan.boundary.map(project),'#fff',2,true);
    for (const sortie of plan.sorties) {
      if (view!=='all' && view!=='low' && String(sortie.number)!==view) continue;
      path(sortie.points.map(project), COLORS[(sortie.number-1)%COLORS.length], 2);
    }
    if (completedSections?.length) {
      ctx.setLineDash([5, 5]);
      for (const section of completedSections) path(section.map(project), '#cbd5e1', 2.5);
      ctx.setLineDash([]);
    }
    if (replay.length) {
      const groups = [];
      let group = [];
      for (const p of replay) {
        if (p.time > offset) break;
        if (group.length && p.time - group.at(-1).time > 2000) {
          groups.push(group);
          group = [];
        }
        group.push(p);
      }
      groups.push(group);
      for (const points of groups) path(points.map(p=>bounds.project(...p.position)), '#f9fafb', 3);
    }
    function dot(x,y,color,radius) {
      ctx.beginPath();
      ctx.arc(x,y,radius,0,Math.PI*2);
      ctx.fillStyle=color;
      ctx.fill();
      ctx.lineWidth=2;
      ctx.strokeStyle='#10211a';
      ctx.stroke();
    }
    const [x,y] = project(plan.home);
    dot(x,y,'#facc15',8);
    ctx.font='bold 10px system-ui';
    ctx.fillStyle='#10211a';
    ctx.textAlign='center';
    ctx.textBaseline='middle';
    ctx.fillText('H',x,y+.5);
    if (current) dot(...bounds.project(...current.position),'#ff745e',6);
  }, [plan,bounds,view,replay,offset,current,completedSections]);

  const image = field && IMAGE_SERVICE+'/export?'+new URLSearchParams({
    bbox:bounds.bbox.join(','),bboxSR:'3857',imageSR:'3857',size:WIDTH+','+HEIGHT,
    format:'jpg',f:'image',transparent:'false',
  });
  const showRecorded = Boolean(recordings?.sorties.length);
  return (
    <section className="rounded-xl overflow-hidden border border-emerald-600/30" aria-label={t('Survey map','نقشهٔ مسیر پرواز')}>
      <div className="relative bg-emerald-950" style={{aspectRatio: WIDTH+'/'+HEIGHT}}>
        {image && imageStatus!=='failed' && <img src={image} onLoad={()=>setImageStatus('loaded')}
          onError={()=>setImageStatus('failed')}
          alt={t('Published parcel on aerial imagery','قطعهٔ منتشرشده روی تصویر هوایی')}
          className="absolute inset-0 w-full h-full"/>}
        <canvas ref={canvas} width={WIDTH} height={HEIGHT} className="absolute inset-0 w-full h-full"
          aria-label={t('Field boundary, planned sorties and home station','مرز مزرعه، مسیر نوبت‌ها و پایگاه')}/>
        {field && <a className="absolute bottom-1 left-1 bg-black/75 text-white text-xs px-2 py-1 rounded"
          href={IMAGE_SERVICE} target="_blank" rel="noreferrer">Esri World Imagery</a>}
      </div>
      <div className="p-3 space-y-2 text-sm">
        {image && imageStatus==='loading' && <p role="status">{t('Loading aerial imagery…','در حال بارگیری تصویر هوایی…')}</p>}
        {imageStatus==='failed' && <p role="status">{t('Aerial image unavailable','تصویر هوایی بارگیری نشد')}</p>}
        <p>{t('White outline: published boundary · H: takeoff, landing and battery station','خط سفید: مرز قطعه · H: پایگاه برخاست، فرود و تعویض باتری')}</p>
        {completedSections?.length > 0 && <p>{t('Dashed line: scan marked complete by the operator','خط‌چین: اسکن تکمیل‌شده طبق تأیید اپراتور')}</p>}
        <ul className="flex flex-wrap gap-x-3 gap-y-1">
          {plan.sorties.map(s=><li key={s.number} className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className="w-3 h-3 rounded-full" style={{background:COLORS[(s.number-1)%COLORS.length]}}/>
            {t('Sortie','نوبت')} {s.number}
          </li>)}
        </ul>
        <label className="flex items-center flex-wrap gap-2">
          {t('Map view','نمای نقشه')}
          <select className="border rounded p-1 text-emerald-950 bg-emerald-50" value={view}
            onChange={e=>{setView(e.target.value);setOffset(0);setPlay(false);}}>
            <option value="all">{t('All planned sorties','همهٔ نوبت‌های برنامه‌ریزی‌شده')}</option>
            {plan.sorties.map(s=><option key={s.number} value={s.number}>{t('Sortie','نوبت')} {s.number}</option>)}
            {recordings?.early_return && <option value="low">{t('Battery-triggered return and resume','برگشت با افت باتری و ادامهٔ پوشش')}</option>}
          </select>
        </label>
        {showRecorded && <p>{t('Recorded PX4 SIH telemetry','تله‌متری ثبت‌شدهٔ PX4 SIH')} · {recordings.sorties.length}/{plan.sorties.length}</p>}
        {showRecorded && view==='all' && <p>{t('Select a sortie to replay its recorded path.','برای بازپخش مسیر ثبت‌شده، یک نوبت را انتخاب کن.')}</p>}
        {current && <>
          <button className="rounded border px-3 py-1" onClick={()=>{if(offset>=duration)setOffset(0);setPlay(!play);}}>
            {play ? t('Pause','مکث') : t('Play simulator telemetry','پخش تله‌متری شبیه‌ساز')}
          </button>
          <input className="w-full" type="range" min="0" max={duration} value={offset} step="100"
            aria-label={t('Replay time','زمان بازپخش')} onChange={e=>setOffset(Number(e.target.value))}/>
          <p>{t('White track: recorded position · coral: aircraft','رد سفید: مسیر ثبت‌شده · نارنجی: کواد')} · {Math.round(offset/1000)} s · {current.alt} m · {current.battery ?? '—'}%</p>
        </>}
        {view==='low' && current && <p>
          {current.phase==='return'
            ? t('Battery-triggered return to H','برگشت به پایگاه با افت باتری')
            : t('Resumed from the first unfinished section on a fresh simulated pack','ادامه از نخستین بخش ناتمام با باتری تازهٔ شبیه‌سازی‌شده')}
        </p>}
        {view==='low' && recordings?.early_return && <p>
          {t('Return commanded at','فرمان برگشت در')} {recordings.early_return.battery_percent}% · {t('Lowest battery before landing','کمترین شارژ تا فرود')} {recordings.early_return.return.minimum_battery}% · {t('Scan sections completed before return','قطعهٔ اسکن‌شده پیش از برگشت')} {recordings.early_return.completed_sections}/{recordings.early_return.planned_sections}
        </p>}
        {view==='low' && current && <p>
          {t('Playback compresses time spent changing the simulated pack.','وقفهٔ تعویض باتری شبیه‌سازی‌شده در بازپخش کوتاه شده است.')}
        </p>}
      </div>
    </section>
  );
}
