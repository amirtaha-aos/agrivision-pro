import React from 'react';

function csvCell(value) {
  if (typeof value === 'number') return String(value);
  const text = String(value ?? '');
  const safe = /^[\s\uFEFF]*[=+@-]|^[\t\r\n]/.test(text) ? "'" + text : text;
  return '"' + safe.replace(/"/g, '""') + '"';
}

function downloadScoutingCsv(queue) {
  const {source} = queue.provenance;
  const header = [
    'observation_id', 'latitude_wgs84', 'longitude_wgs84', 'priority_score',
    'reason', 'visible_yellow_percent', 'source_images', 'location_methods',
    'source_type', 'source_sha256', 'ground_verification', 'ground_result', 'ground_notes',
  ];
  const rows = queue.features.map(({geometry, properties: p}) => [
    p.observation_id, geometry.coordinates[1], geometry.coordinates[0], p.priority_score,
    p.reason, p.visible_yellow_percent, p.source_images.join(' | '), p.location_methods.join(' | '),
    source.type, source.sha256, p.ground_verification, '', '',
  ]);
  const csv = [header, ...rows].map(row => row.map(csvCell).join(',')).join('\r\n') + '\r\n';
  const url = URL.createObjectURL(new Blob(['\uFEFF', csv], {type: 'text/csv;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'scouting-visits.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function ScoutingReport({report, language, downloadJson}) {
  const t = (en, fa) => language === 'fa' ? fa : en;
  const orthomosaic = report.source.type === 'rgb_orthomosaic';
  const queue = report.scouting_points;
  const preview = queue.features.slice(0, 10);
  const coverage = queue.provenance.evidence_supported_area_percent;

  return <div className="my-4 space-y-3">
    {orthomosaic ? <>
      <p>{t('Candidate regions inside boundary', 'ناحیه‌های پیشنهادی داخل مرز')} {report.candidate_regions_inside_boundary}
        {' · '}{t('Assessable', 'قابل ارزیابی')} {report.assessable_candidates}
        {' · '}{t('Insufficient detail', 'جزئیات ناکافی')} {report.unassessable_candidates}</p>
      <p className="text-sm">{t(
        'Automatic foliage regions can merge or split. Image coverage is based on the supplied bounds. Internal gaps require review.',
        'ناحیه‌های شاخ‌وبرگ ممکن است ادغام یا چندتکه شوند. پوشش تصویر بر اساس کران‌های واردشده است. حفره‌های داخل تصویر نیاز به بررسی دارند.'
      )}</p>
    </> : <p>{t('Distinct submitted plant IDs', 'شناسه‌های یکتای گیاه در دادهٔ ورودی')} {report.observed_unique_plants}</p>}
    <p>{t('Area with colour estimates', 'مساحت دارای برآورد رنگی')} {coverage.toFixed(1)}%
      {' · '}{t('Area without data', 'مساحت بدون داده')} {queue.provenance.no_data_area_percent.toFixed(1)}%</p>

    <h4 className="font-semibold">{t('Ground scouting queue', 'فهرست بازدید زمینی')} · {queue.features.length}</h4>
    <p className="text-sm">{orthomosaic
      ? t(
        `The trial threshold is ${report.source.review_yellow_percent}% visible yellow foliage. Verify the cause on site.`,
        `آستانهٔ آزمایشی ${report.source.review_yellow_percent}٪ زردی قابل مشاهده است. علت را در محل بررسی کن.`
      )
      : t('Priority comes from the concern score in the submitted observations.', 'اولویت از امتیاز نگرانیِ ثبت‌شده در مشاهدات ورودی می‌آید.')}</p>
    {preview.length ? <div className="overflow-x-auto">
      <table className="w-full text-sm text-start">
        <thead><tr className="border-b border-emerald-600/30">
          <th scope="col" className="p-2 text-start">{t('Observation', 'مشاهده')}</th>
          <th scope="col" className="p-2 text-start">{t('Latitude, longitude', 'عرض و طول جغرافیایی')}</th>
          <th scope="col" className="p-2 text-start">{t('Reason to visit', 'دلیل بازدید')}</th>
          <th scope="col" className="p-2 text-start">{t('Source image and location method', 'مرجع تصویر و روش جانمایی')}</th>
        </tr></thead>
        <tbody>{preview.map(({geometry, properties: p}) => <tr key={p.observation_id} className="border-b border-emerald-600/15 align-top">
          <td className="p-2"><span className="break-all">{p.observation_id}</span><div>{t('Ground review required', 'نیازمند بررسی زمینی')}</div></td>
          <td className="p-2 whitespace-nowrap" dir="ltr">{geometry.coordinates[1].toFixed(7)}, {geometry.coordinates[0].toFixed(7)}</td>
          <td className="p-2">{orthomosaic
            ? `${t('Visible yellowing', 'زردی قابل مشاهده')} ${p.visible_yellow_percent.toFixed(1)}%`
            : `${t('Reported concern', 'نگرانی ثبت‌شده')} ${p.priority_score.toFixed(2)}`}</td>
          <td className="p-2 break-all">{p.source_images.join(' · ')}<div>{p.location_methods.map(method => ({
            surveyed: t('Surveyed', 'برداشت زمینی'),
            orthomosaic: t('Orthomosaic', 'ارتوموزائیک'),
            calibrated_projection: t('Calibrated projection', 'تصویر کالیبره‌شده'),
          }[method] || method)).join(' · ')}</div></td>
        </tr>)}</tbody>
      </table>
    </div> : <p className="text-sm">{t(
      'No observation met the visit threshold. Review the areas without supporting observations separately.',
      'هیچ مشاهده‌ای به آستانهٔ بازدید نرسید. نواحی بدون شاهد را جداگانه بررسی کن.'
    )}</p>}
    {queue.features.length > 0 && <p className="text-sm">{t(
      'In the offline CSV, record whether each visit confirmed the concern, rejected it, or could not reach the point.',
      'در CSV آفلاین ثبت کن که مورد تأیید شد، رد شد یا نقطه پیدا نشد یا در دسترس نبود.'
    )}</p>}
    {queue.features.length > preview.length && <p className="text-sm">{t('Showing the first 10 visits. Exports include every visit.', '۱۰ بازدید اول نمایش داده شده‌اند. خروجی‌ها همهٔ بازدیدها را دارند.')}</p>}
    {report.yield_estimate ? <p>{t('Ground sample yield interval (kg)', 'دامنهٔ برداشت بر اساس نمونهٔ زمینی (کیلوگرم)')}
      {' '}{report.yield_estimate.interval_95_kg.map(x=>x.toFixed(0)).join(' – ')}</p>
      : <p className="text-sm">{t('Yield needs representative ground samples.', 'برآورد برداشت به نمونه‌های نمایندهٔ زمینی نیاز دارد.')}</p>}
    <p className="text-sm">{t('View the spatial layer in Coordinates.', 'لایهٔ مکانی را در بخش مختصات ببین.')}</p>
    <div className="flex flex-wrap gap-4">
      {queue.features.length > 0 && <>
        <button type="button" className="underline" onClick={()=>downloadScoutingCsv(queue)}>{t('Offline visits CSV', 'فهرست آفلاین بازدید CSV')}</button>
        <button type="button" className="underline" onClick={()=>downloadJson('scouting-points.geojson', queue)}>{t('Visit points GeoJSON', 'نقاط بازدید GeoJSON')}</button>
      </>}
      <button type="button" className="underline" onClick={()=>downloadJson('scouting-layer.geojson', report.contour)}>{t('Scouting map GeoJSON', 'نقشهٔ بازدید GeoJSON')}</button>
      <button type="button" className="underline" onClick={()=>downloadJson('field-report.json', report)}>{t('Customer report JSON', 'گزارش مشتری JSON')}</button>
    </div>
  </div>;
}
