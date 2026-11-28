import React from 'react';
import {fireEvent, render, screen} from '@testing-library/react';
import ScoutingReport from './ScoutingReport';

test('the orchard report keeps crown proposals separate and exports the exact visit points', ()=>{
  const provenance = {source: {type: 'rgb_orthomosaic'}, evidence_supported_area_percent: 20,
    no_data_area_percent: 80};
  const scouting_points = {type:'FeatureCollection', provenance, features:[{
    geometry:{type:'Point', coordinates:[-73.1234, 45.4567]},
    properties:{observation_id:'crown-4', visible_yellow_percent:26.4,
      source_images:['frame-03.tif'], location_methods:['orthomosaic']},
  }]};
  const report = {source:{type:'rgb_orthomosaic', review_yellow_percent:18}, observed_unique_plants:12,
    candidate_regions_inside_boundary:15, assessable_candidates:12, unassessable_candidates:3,
    scouting_points, contour:{type:'FeatureCollection', features:[], provenance}};
  const downloadJson = jest.fn();
  render(<ScoutingReport report={report} language="en" downloadJson={downloadJson} />);
  expect(screen.getByText('Ground scouting queue · 1')).toBeInTheDocument();
  expect(screen.getByText('45.4567000, -73.1234000')).toBeInTheDocument();
  expect(screen.getByText('Visible yellowing 26.4%')).toBeInTheDocument();
  expect(screen.getByText('frame-03.tif')).toBeInTheDocument();
  expect(screen.queryByText(/Distinct submitted plant IDs/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name:'Visit points GeoJSON'}));
  expect(downloadJson).toHaveBeenCalledWith('scouting-points.geojson', scouting_points);
});
