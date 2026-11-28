import React, { useEffect, useRef, useState } from 'react';

const hints = {
  underexposed: [
    'Image too dark. Check exposure or capture the area in more even light.',
    'تصویر بیش از حد تاریک است. نوردهی را بررسی کن یا این بخش را در نور یکنواخت‌تر دوباره ثبت کن.',
  ],
  clipped_highlights: [
    'Highlights are blown out. Lower the camera exposure or avoid glare.',
    'بخش‌هایی از تصویر به‌خاطر نور شدید جزئیاتشان را از دست داده‌اند. نوردهی را کمتر کن یا زاویهٔ دوربین را نسبت به بازتاب نور تغییر بده.',
  ],
  blur_or_low_texture: [
    'Too little visible detail. Check focus and motion blur before capturing again.',
    'جزئیات تصویر کم است. قبل از ثبت دوباره، فوکوس و تاری ناشی از حرکت را بررسی کن.',
  ],
  uneven_exposure: [
    'Much of the frame is too dark or bright for colour analysis. Try more even lighting.',
    'بخش زیادی از فریم برای تحلیل رنگ بیش از حد تاریک یا روشن است. با نور یکنواخت‌تر دوباره ثبت کن.',
  ],
};

function qualityHint(quality) {
  const issue = Object.keys(hints).find(key => quality.issues.includes(key));
  if (issue) return issue;
  return quality.light_support_pct < 75 ? 'uneven_exposure' : null;
}

export default function CaptureQualityAlarm({ quality, fa }) {
  const [warning, setWarning] = useState(null);
  const [sound, setSound] = useState(false);
  const [soundError, setSoundError] = useState(false);
  const consecutive = useRef(0);
  const warningActive = Boolean(quality && warning);
  const audio = useRef(null);

  useEffect(() => {
    if (!quality) {
      consecutive.current = 0;
      setWarning(null);
      return;
    }
    const hint = qualityHint(quality);
    consecutive.current = hint
      ? Math.max(0, consecutive.current) + 1
      : Math.min(0, consecutive.current) - 1;
    if (consecutive.current >= 3) setWarning(hint);
    if (consecutive.current === -5) setWarning(null);
  }, [quality]);

  useEffect(() => {
    const context = audio.current;
    if (!warningActive || !sound || context?.state !== 'running') return;
    const tone = context.createOscillator();
    const volume = context.createGain();
    const now = context.currentTime;
    tone.frequency.value = 740;
    volume.gain.setValueAtTime(0, now);
    volume.gain.linearRampToValueAtTime(.09, now + .025);
    volume.gain.linearRampToValueAtTime(0, now + .24);
    tone.connect(volume);
    volume.connect(context.destination);
    tone.onended = () => { tone.disconnect(); volume.disconnect(); };
    tone.start(now);
    tone.stop(now + .24);
  }, [warningActive, sound]);

  useEffect(() => () => { audio.current?.close().catch(() => {}); audio.current = null; }, []);

  async function toggleSound() {
    if (sound) { setSound(false); return; }
    try {
      audio.current ??= new window.AudioContext();
      await audio.current.resume();
      setSound(true);
      setSoundError(false);
    } catch {
      setSoundError(true);
    }
  }

  return (
    <div className="space-y-2">
      <button type="button" aria-pressed={sound} onClick={toggleSound}
        className="w-full rounded-lg border border-emerald-500/40 px-3 py-2 text-sm">
        {fa ? 'صدای هشدار' : 'Alarm sound'} · {fa ? (sound ? 'روشن' : 'خاموش') : (sound ? 'On' : 'Off')}
      </button>
      {soundError && <p className="text-sm">{fa ? 'پخش صدای هشدار در این مرورگر در دسترس نیست.' : 'Alarm sound is unavailable in this browser.'}</p>}
      {quality && warning && <div role="alert" className="rounded-lg border border-amber-500 bg-amber-50 p-3 text-sm text-amber-950">
        <strong>{fa ? 'هشدار کیفیت تصویر' : 'Capture quality warning'}</strong>
        <p className="mt-1">{hints[warning][fa ? 1 : 0]}</p>
      </div>}
    </div>
  );
}
