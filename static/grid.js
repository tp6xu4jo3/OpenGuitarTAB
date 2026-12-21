// Grid positions are local to each actual measure, including pickups and changes.
function timelineGrid(measures,end){
 const points=new Map();
 for(const m of measures){const [num,den]=m.meter.split('/').map(Number),start=m.start_beat,stop=Math.min(m.end_beat,end);
  const grouping=den===8&&num===7?[[3,2,2],[2,2,3],[2,3,2],[3,2,2]][m.grouping??0]:null;
  const cuts=grouping?[grouping[0]*.5,(grouping[0]+grouping[1])*.5]:[];
  for(let k=0;start+k*.125<=stop+1e-7;k++){const beat=start+k*.125;if(beat>end+1e-7)break;const relative=k*.125;
   const point={beat,bar:k===0,measure:m,group:cuts.some(x=>Math.abs(x-relative)<1e-7),pulse:Math.abs(relative/(4/den)-Math.round(relative/(4/den)))<1e-7,sixteenth:k%2===0};
   const key=Math.round(beat*8);if(!points.has(key)||point.bar)points.set(key,point);
  }
 }
 return [...points.values()].sort((a,b)=>a.beat-b.beat);
}
if(typeof module!=='undefined')module.exports={timelineGrid};
