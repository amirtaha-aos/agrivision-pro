import React, {useEffect, useState} from 'react';
import {API_CONFIG} from './api/config';

export default function PilotEvidence({language}) {
  const t = (en, fa) => language === 'fa' ? fa : en;
  const endpoint = API_CONFIG.MAVLINK_API + '/api/operations/pilot-evidence';
  const [record, setRecord] = useState(null);
  const [open, setOpen] = useState(false);

  useEffect(()=>{
    const request = new AbortController();
    fetch(endpoint, {signal: request.signal})
      .then(response=>response.ok ? response.json() : null)
      .then(result=>{ if (!request.signal.aborted) setRecord(result); })
      .catch(()=>{});
    return ()=>request.abort();
  },[endpoint]);

  if (!record) return null;
  return <details className="mb-4 border-b border-emerald-600/25 pb-3" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold">{t('Recorded PX4 simulation run', 'آزمون ثبت‌شدهٔ شبیه‌سازی PX4')}</summary>
    <div className="mt-3 space-y-2 text-sm">
      <p>{record.location} · {record.simulator}</p>
      <p>{t('Survey rows verified', 'ردیف‌های پیمایش تأییدشده')} {record.swaths_verified}
        {' · '}{t('Recorded distance', 'مسیر ثبت‌شده')} {record.flown_track_distance_m} m
        {' · '}{t('Simulated flight time', 'زمان پرواز شبیه‌سازی‌شده')} {record.simulated_flight_seconds} s</p>
      {(!record.qgroundcontrol_import_verified || !record.geofence_uploaded) && <p>{t(
        'QGroundControl import and geofence enforcement remain open for verification.',
        'ورود میشن در QGroundControl و اجرای حصار هنوز نیاز به تأیید دارند.'
      )}</p>}
      {open && record.files.includes('replay') && <video className="max-w-screen-md w-full rounded-lg" controls preload="none"
        aria-label={t('Replay of recorded simulator telemetry', 'بازپخش تله‌متری ثبت‌شدهٔ شبیه‌ساز')}
        src={endpoint+'/replay'} />}
      <div className="flex flex-wrap gap-4">
        {record.files.includes('telemetry') && <a className="underline" href={endpoint+'/telemetry'}>{t('Telemetry CSV', 'تله‌متری CSV')}</a>}
        {record.files.includes('px4-log') && <a className="underline" href={endpoint+'/px4-log'}>{t('PX4 flight log', 'لاگ پرواز PX4')}</a>}
      </div>
    </div>
  </details>;
}
