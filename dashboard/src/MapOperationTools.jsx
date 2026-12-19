import React,{useEffect,useState} from 'react';
import { readPreference, saveFieldEntries } from './preferences';
import {matchesBoundary,readSavedBoundary} from './farmBoundary';

export default function MapOperationTools({viewer,Cesium,language,onBoundaryChange,onWeatherPoint}) {
  const fa=language==='fa',t=(a,b)=>fa?b:a;
  const [mode,setMode]=useState('view'),[points,setPoints]=useState(readSavedBoundary),[home,setHome]=useState(null),[message,setMessage]=useState('');
  const [showLegend,setShowLegend]=useState(false);
  const [revision,setRevision]=useState(0);

  useEffect(()=>{
    const ownedEntities=[]; let ownedLayer=null;
    const boundary=readSavedBoundary();
    setShowLegend(false);
    setPoints(boundary);
    if (boundary.length>=3) {
      const positions = Cesium.Cartesian3.fromDegreesArray(boundary.flatMap(p=>[p.lon,p.lat]));
      viewer.camera.flyToBoundingSphere(Cesium.BoundingSphere.fromPoints(positions), {
        duration: .8,
        offset: new Cesium.HeadingPitchRange(0, -Math.PI/2, 0),
      });
    }
    const saved=readPreference('agrivision-home');if(saved){const [lat,lon]=saved.split(',').map(Number);if(Number.isFinite(lat)&&Number.isFinite(lon))setHome({lat,lon});}
    let cancelled=false;
    const planText=readPreference('agrivision-survey');
    if(planText){try{const plan=JSON.parse(planText);if(matchesBoundary(plan,boundary))plan.sorties.forEach((s,i)=>{ownedEntities.push(viewer.entities.add({name:'Sortie '+s.number,polyline:{positions:Cesium.Cartesian3.fromDegreesArray(s.points.flatMap(p=>[p.lon,p.lat])),width:3,clampToGround:true,material:Cesium.Color.fromHsl(i/Math.max(1,plan.sorties.length),.8,.55)}}));});}catch{setMessage(t('Saved plan could not be read','طرح ذخیره‌شده قابل خواندن نیست'));}}
    const reportText=readPreference('agrivision-field-report');
    if (reportText) {
      try {
        const report = JSON.parse(reportText);
        if (matchesBoundary(report, boundary)) {
          const layer = {
            type: 'FeatureCollection',
            features: [...report.contour.features, ...(report.scouting_points?.features || [])],
          };
          Cesium.GeoJsonDataSource.load(layer, {clampToGround: true}).then(data=>{
            if (cancelled) return;
            const now = Cesium.JulianDate.now();
            const colors = {review:'#dc2626', watch:'#ca8a04', low_observed_concern:'#15803d', no_data:'#6b7280'};
            for (const entity of data.entities.values) {
              const properties = entity.properties.getValue(now);
              if (entity.polygon) {
                entity.polygon.material = Cesium.Color.fromCssColorString(colors[properties.status] || colors.no_data).withAlpha(.65);
                entity.polygon.outline = false;
                entity.description = properties.concern == null ? t('No data', 'بدون داده')
                  : t('Interpolated concern ', 'شاخص درون‌یابی‌شده ') + properties.concern.toFixed(2);
              } else if (entity.position && properties.observation_id) {
                entity.billboard = undefined;
                entity.point = {pixelSize: 10, color: Cesium.Color.WHITE, outlineColor: Cesium.Color.BLACK,
                  outlineWidth: 2, heightReference: Cesium.HeightReference.CLAMP_TO_GROUND};
                entity.label = {text: properties.observation_id, font: '13px sans-serif',
                  pixelOffset: new Cesium.Cartesian2(0, -17), heightReference: Cesium.HeightReference.CLAMP_TO_GROUND};
                entity.name = t('Ground scouting point', 'نقطهٔ بازدید زمینی');
                entity.description = t('Source image and reason are listed in the field report.', 'مرجع تصویر و علت بازدید در گزارش مزرعه آمده است.');
              }
            }
            ownedLayer = data;
            viewer.dataSources.add(data);
            setShowLegend(true);
          }).catch(()=>{
            if (!cancelled) setMessage(t('Spatial layer failed to load','بارگذاری لایهٔ مکانی ناموفق بود'));
          });
        }
      } catch {
        setMessage(t('Saved report could not be read','گزارش ذخیره‌شده قابل خواندن نیست'));
      }
    }
    return()=>{cancelled=true;if(!viewer.isDestroyed()){ownedEntities.forEach(e=>viewer.entities.remove(e));if(ownedLayer)viewer.dataSources.remove(ownedLayer,true);}};
  // The owning map mounts this component once its viewer is ready.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[viewer,Cesium,revision]);
  useEffect(()=>{onBoundaryChange?.(points);},[onBoundaryChange,points]);
  useEffect(()=>{const entities=[];if(points.length){entities.push(viewer.entities.add({polyline:{positions:Cesium.Cartesian3.fromDegreesArray((points.length>=3?[...points,points[0]]:points).flatMap(p=>[p.lon,p.lat])),width:3,clampToGround:true,material:Cesium.Color.WHITE}}));points.forEach(p=>entities.push(viewer.entities.add({position:Cesium.Cartesian3.fromDegrees(p.lon,p.lat),point:{pixelSize:8,color:Cesium.Color.WHITE,heightReference:Cesium.HeightReference.CLAMP_TO_GROUND}})));}if(home)entities.push(viewer.entities.add({position:Cesium.Cartesian3.fromDegrees(home.lon,home.lat),label:{text:'H',fillColor:Cesium.Color.YELLOW,font:'20px sans-serif',heightReference:Cesium.HeightReference.CLAMP_TO_GROUND}}));return()=>{if(!viewer.isDestroyed())entities.forEach(e=>viewer.entities.remove(e));};},[points,home,viewer,Cesium]);
  useEffect(() => {
    if (mode === 'view') return undefined;
    const handler = new Cesium.ScreenSpaceEventHandler(viewer.scene.canvas);
    handler.setInputAction(event => {
      const ray = viewer.camera.getPickRay(event.position);
      const position = ray && viewer.scene.globe.pick(ray, viewer.scene);
      if (!position) return;
      const coordinate = Cesium.Cartographic.fromCartesian(position);
      const point = { lat: Cesium.Math.toDegrees(coordinate.latitude), lon: Cesium.Math.toDegrees(coordinate.longitude) };
      if (mode === 'weather') {
        onWeatherPoint?.(point);
        setMode('view');
      } else if (mode === 'home') {
        setHome(point);
        setMode('view');
      } else {
        setPoints(previous => [...previous, point]);
      }
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK);
    return () => handler.destroy();
  }, [mode, viewer, Cesium, onWeatherPoint]);
  function save() {
    if (points.length < 3 || !home) {
      setMessage(t('Draw at least three corners and select home','حداقل سه گوشه و یک پایگاه مشخص کن'));
      return;
    }
    try {
      saveFieldEntries({
        'agrivision-survey': null,
        'agrivision-boundary': points.map(p => p.lat + ',' + p.lon).join('\n'),
        'agrivision-home': home.lat + ',' + home.lon,
      });
    } catch {
      setMessage('Farm could not be saved. Check browser storage and try again.');
      return;
    }
    setRevision(i => i + 1);
    setMode('view');
    setMessage(t('Saved. Open Farm Scanner to calculate battery sorties.','ذخیره شد. برای محاسبهٔ نوبت‌های باتری به اسکن مزرعه برو.'));
  }
  const btn='rounded-lg px-3 py-2 border border-emerald-500/40';
  return <section dir={fa?'rtl':'ltr'} className="mb-4 p-4 rounded-xl bg-emerald-950 text-emerald-50">
    <div className="flex flex-wrap gap-2 items-center">
      <button className={btn} aria-pressed={mode==='boundary'} onClick={()=>setMode(mode==='boundary'?'view':'boundary')}>{t('Draw boundary','رسم مرز')} · {points.length}</button>
      <button className={btn} onClick={()=>{setPoints([]);setHome(null);setMode('boundary');}}>{t('Draw a new farm','رسم مزرعهٔ جدید')}</button>
      <button className={btn} onClick={()=>setPoints(p=>p.slice(0,-1))}>{t('Undo corner','حذف گوشهٔ آخر')}</button>
      <button className={btn} aria-pressed={mode==='home'} onClick={()=>setMode('home')}>{t('Select home / swap station','انتخاب پایگاه و تعویض باتری')}</button>
      <button className={btn} onClick={save}>{t('Save farm','ذخیرهٔ مزرعه')}</button>
      {onWeatherPoint && <button type="button" className={btn} aria-pressed={mode==='weather'}
        onClick={()=>{setMessage('');setMode(mode==='weather'?'view':'weather');}}>Pick weather point</button>}
      <button className={btn} onClick={()=>viewer.scene.morphTo2D(0)}>{t('2D map','نقشهٔ دوبعدی')}</button>
      <button className={btn} onClick={()=>viewer.scene.morphTo3D(0)}>{t('3D globe','کرهٔ سه‌بعدی')}</button>
    </div>
    <p className="text-sm mt-2" role="status">{message||(mode==='view'?t('Locate the farm using search, then mark its corners on the aerial image.','مزرعه را با جست‌وجو پیدا کن و گوشه‌ها را روی تصویر هوایی مشخص کن.'):t('Click the aerial image to select a point.','برای انتخاب نقطه روی تصویر هوایی کلیک کن.'))}</p>
    {showLegend&&<p className="text-sm mt-2">{t('Red: high priority · Yellow: review · Green: low observed concern · Grey: no data · White points: ground visits','قرمز: اولویت بالا · زرد: بررسی · سبز: نشانهٔ مشاهده‌شده کم · خاکستری: بدون داده · نقاط سفید: بازدید زمینی')}</p>}
  </section>;
}
