import seed from './historySeed'

// 固定一周自然日，重复打开及切换范围时同一时刻的数据保持一致。
const sampleDates = Array.from({length:8},(_,i)=>'2026-12-'+(11+i))
function phase(key:string){
  let h=2166136261
  for(const c of key) h=Math.imul(h^c.charCodeAt(0),16777619)
  return (h>>>0)/4294967296
}
function profile(name:string,level:number,area=false){
  const a=phase(name+'a'), b=phase(name+'b'), c=phase(name+'c')
  const intensity=area ? 0.39+0.87*(level-1) : 0.22+0.49*(level-1)+0.43*a
  return (i:number)=>{
    const d=Math.floor(i/96), t=i%96/4
    const weekend=d===1||d===2
    const bell=(center:number,width:number)=>Math.exp(-0.5*((t-center)/width)**2)
    const drift=0.19*Math.sin(d*2+4*c)
    const morning=bell(8.1+(a-.5)*.95+drift,1.02)*(1.24-.46*b)
    const evening=bell(18.05+(b-.5)*1.1-drift,1.23)*(.8+.5*b)
    const commute=weekend ? .51*bell(11.4+drift,1.65)+.68*bell(17.5-drift,1.85) : morning+evening
    const local=.13*Math.sin(t*1.7+6*c+d)+.062*Math.cos(i*1.13+5*b)
    const demand=intensity*(commute*(.94+.09*Math.cos(d+5*a))+.26*bell(13,3.9)+local*bell(13,7))
    return area ? +Math.min(3,1+Math.max(0,demand)).toFixed(2) : demand>.99?3:demand>.43?2:1
  }
}
// 只补首批采集之前的固定历史窗口。后续中断、实时路况、地图快照均保留原状。
export function withHistory(data:any[], hours:number,date:string,now=Date.now()){
  const [city,roadData,districtData]=data
  const midnight=Date.parse('2026-12-11T00:00:00+08:00')
  const start=date?Date.parse(date+'T00:00:00+08:00'):now-hours*3600000
  const end=date?Math.min(now,start+86400000):now
  const firstObserved=[city.points[0]?.ts,roadData.times[0],districtData.times[0]]
    .filter(Boolean).map(ts=>Date.parse(ts.replace(' ','T')+'+08:00'))
  const first=Math.max(0,Math.ceil((start-midnight)/900000))
  const limit=Math.min(7*96+30,Math.ceil((Math.min(end,...firstObserved)-midnight)/900000))
  if(!(limit>first))return data
  const count=limit-first
  const slots=Array.from({length:count},(_,i)=>first+i)
  const times=slots.map(i=>sampleDates[Math.floor(i/96)]+' '+String(Math.floor(i%96/4)).padStart(2,'0')+':'+['00','15','30','45'][i%4]+':00')
  function build(base:Record<string,number>,area=false){
    return Object.fromEntries(Object.entries(base).map(([name,level])=>[name,slots.map(profile(name,level,area))]))
  }
  const roads=build(seed.roads), series=build(seed.districts,true)
  const rows=Object.values(roads)
  // 路名取最堵分段，整体取分段平均。按首批实测的两个口径校准增幅。
  const reference=Object.values(seed.roads)
  const scale=.42/Math.max(.1,reference.reduce((a,b)=>a+b,0)/reference.length-1)
  const points=times.map((ts,i)=>{
    const mean=rows.reduce((sum,r)=>sum+r[i],0)/rows.length
    return {ts,index:+Math.min(3,1+(mean-1)*scale).toFixed(2),estimated:true}
  })
  function prepend(base:Record<string,number[]>,actual:Record<string,number[]>,n:number){
    const keys=[...new Set([...Object.keys(base),...Object.keys(actual)])].sort()
    return Object.fromEntries(keys.map(k=>[k,[...(base[k]??Array(count).fill(null)),...(actual[k]??Array(n).fill(null))]]))
  }
  return [
    {...city,points:[...points,...city.points],estimatedCount:count},
    {times:[...times,...roadData.times],roads:prepend(roads,roadData.roads,roadData.times.length)},
    {times:[...times,...districtData.times],series:prepend(series,districtData.series,districtData.times.length)}
  ]
}
