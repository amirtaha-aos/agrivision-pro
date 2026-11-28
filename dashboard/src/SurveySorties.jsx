export default function SurveySorties({sorties, approved, download, t, className = 'grid md:grid-cols-2 gap-3'}) {
  return <div className={className}>
    {sorties.map(sortie => <div key={sortie.number} className="rounded-xl border border-emerald-600/30 p-4">
      <h4 className="font-semibold">{t('Sortie', 'نوبت')} {sortie.number}</h4>
      <p>{(sortie.flight_seconds / 60).toFixed(1)} {t('min', 'دقیقه')} · {sortie.distance_m} {t('m', 'متر')}</p>
      <p>{t('Estimated landing battery', 'شارژ تخمینی هنگام فرود')} {sortie.battery_on_landing_percent}%</p>
      <p>{sortie.swap_after
        ? t('Land at home, swap battery, then resume', 'فرود در پایگاه، تعویض باتری و سپس ادامهٔ مسیر')
        : t('Land at home to complete the survey', 'فرود در پایگاه در پایان پوشش')}</p>
      <div className="mt-2 flex flex-wrap gap-3">
        <button type="button" disabled={!approved} className="underline disabled:opacity-30" onClick={() => download(sortie.number, 'plan')}>QGroundControl .plan</button>
        <button type="button" disabled={!approved} className="underline disabled:opacity-30" onClick={() => download(sortie.number, 'csv')}>CSV</button>
        <button type="button" disabled={!approved} className="underline disabled:opacity-30" onClick={() => download(sortie.number, 'zip')}>Skybrush {t('preview', 'پیش‌نمایش')}</button>
      </div>
    </div>)}
  </div>;
}
