// Keep the original score coordinates for matching even after manual edits.
function ensureScoreBaseline(document){
 document.score_baseline??={};
 for(const n of document.quantized_notes){if(!document.score_baseline[n.id])document.score_baseline[n.id]={start_beat:n.score_start,end_beat:n.original_score_end??n.score_end};}
}
if(typeof module!=='undefined')module.exports={ensureScoreBaseline};
