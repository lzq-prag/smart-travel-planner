import { api } from './api/client'

export type Forecast = { date: string; day_weather: string; day_temp_c: number; night_temp_c: number }
type Response = { days: Forecast[] }
// Only public city forecasts. Do not cache failed requests or itinerary information.
const forecasts=new Map<string,{until:number; request:Promise<Response>}>()
export function getForecast(code:string) {
  const entry=forecasts.get(code)
  if(entry && entry.until>Date.now())return entry.request
  const request=api<Response>('/cities/'+encodeURIComponent(code)+'/weather')
  forecasts.set(code,{until:Date.now()+60000,request})
  request.catch(()=>{if(forecasts.get(code)?.request===request)forecasts.delete(code)})
  return request
}
