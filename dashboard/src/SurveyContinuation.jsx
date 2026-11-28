import {useState} from 'react';
import SurveyMap from './SurveyMap';
import SurveySorties from './SurveySorties';

function scanSections({points}) {
  return points.flatMap((point, index) => point.action === 'scan_end' && points[index - 1]?.action === 'scan_start'
    ? [[points[index - 1], point]] : []);
}

export default function SurveyContinuation({plan, field, fa, api, download}) {
  const t = (en, persian) => fa ? persian : en;
  const [sortieNumber, setSortieNumber] = useState(plan.sorties[0].number);
  const [completed, setCompleted] = useState('');
  const [landed, setLanded] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const sections = scanSections(plan.sorties.find(sortie => sortie.number === sortieNumber));
  const sectionCount = sections.length;
  const completedSections = Number(completed);
  const validProgress = completed !== '' && Number.isInteger(completedSections)
    && completedSections >= 0 && completedSections <= sectionCount;
  const control = 'w-full rounded-lg border border-emerald-600/40 bg-transparent p-2';

  function clearPreview() {
    setResult(null);
    setReviewed(false);
    setError('');
  }

  async function preview() {
    if (!landed || !validProgress) return;
    clearPreview();
    setBusy(true);
    const checkpoint = {survey: plan.inputs, sortie_number: sortieNumber, completed_sections: completedSections};
    try {
      const response = await api('resume', checkpoint);
      const previousSections = plan.sorties.filter(sortie => sortie.number < sortieNumber).flatMap(scanSections);
      const confirmedSections = [...previousSections, ...sections.slice(0, completedSections)];
      setResult({plan: await response.json(), checkpoint, confirmedSections});
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return <fieldset disabled={busy} className="mt-6 space-y-3 rounded-xl border border-emerald-600/30 p-4">
    <legend className="px-2 text-lg font-semibold">{t('Resume after a battery swap', 'ادامهٔ مأموریت بعد از تعویض باتری')}</legend>
    <div className="grid gap-3 md:grid-cols-2">
      <label>{t('Interrupted sortie', 'نوبت متوقف‌شده')}
        <select className={control} value={sortieNumber} onChange={event => {
          setSortieNumber(Number(event.target.value));
          setCompleted('');
          clearPreview();
        }}>
          {plan.sorties.map(sortie => <option key={sortie.number} value={sortie.number}>{t('Sortie', 'نوبت')} {sortie.number}</option>)}
        </select>
      </label>
      <label>{t('Completed scan sections in this sortie', 'بخش‌های اسکن‌شده در همین نوبت')}
        <input className={control} type="number" min="0" max={sectionCount} step="1"
          value={completed} onChange={event => {setCompleted(event.target.value); clearPreview();}} />
      </label>
    </div>
    <p className="text-sm">
      {t('Count consecutive scan sections confirmed from the start of this sortie. Earlier sorties are assumed complete.', 'بخش‌های اسکن‌شدهٔ پیاپی را از ابتدای همین نوبت بشمار. نوبت‌های قبلی کامل فرض می‌شوند.')}
      {' · '}{sectionCount} {t('sections in this sortie', 'بخش در این نوبت')}
    </p>
    <label className="flex items-start gap-2">
      <input type="checkbox" checked={landed} onChange={event => {setLanded(event.target.checked); clearPreview();}} />
      {t('I confirmed the aircraft landed and disarmed, and checked the recorded scan progress.', 'فرود و دیس‌آرم کواد و پیشرفت ثبت‌شدهٔ اسکن را تأیید می‌کنم.')}
    </label>
    <button type="button" disabled={!landed || !validProgress}
      className="rounded-lg bg-emerald-950 px-4 py-2 text-emerald-50 disabled:opacity-50" onClick={preview}>
      {busy ? t('Calculating…', 'در حال محاسبه…') : t('Preview remaining survey', 'پیش‌نمایش مسیر باقی‌مانده')}
    </button>
    {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
    {result && (result.plan.sorties.length === 0
      ? <p role="status">{t('All survey sections are marked complete.', 'همهٔ بخش‌های اسکن کامل ثبت شده‌اند.')}</p>
      : <>
        <h3 className="font-semibold">{t('Remaining survey', 'مسیر باقی‌مانده')} · {result.plan.sorties.length} {t('sorties', 'نوبت')} · {result.plan.total_minutes} {t('min', 'دقیقه')}</h3>
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
          <SurveyMap plan={result.plan} field={field} fa={fa} allowReplay={false}
            completedSections={result.confirmedSections} />
          <div className="space-y-3">
            <label className="flex items-start gap-2">
              <input type="checkbox" checked={reviewed} onChange={event => setReviewed(event.target.checked)} />
              {t('I reviewed the remaining route and battery assumptions for QGroundControl.', 'مسیر باقی‌مانده و فرض‌های باتری را برای QGroundControl بررسی کردم.')}
            </label>
            <SurveySorties sorties={result.plan.sorties} approved={reviewed} t={t} className="grid gap-3"
              download={(number, format) => download(number, format, result.checkpoint)} />
          </div>
        </div>
      </>)}
  </fieldset>;
}
