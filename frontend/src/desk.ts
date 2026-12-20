import {reactive} from "vue";
export const desk=reactive({
  hand:0,open:false,sending:false,stage:"",follow:true,unread:false,seq:0,draft:"",auto:false,
  road:"",ts:"",hours:24,selectedTime:"",mapFocus:"",historyDate:"",historySource:"amap",historyRoad:"",eventArea:"",detail:null as any,
  replayId:"",revision:0,workflow:"",page:"路网监测"
});
export function ask(q="",auto=false){
  desk.open=true;desk.unread=false;
  if(q){desk.draft=q;desk.auto=auto;desk.seq++}
}

