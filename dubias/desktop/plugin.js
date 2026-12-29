import { SIDEBAR_NAV_AREA, ROUTES_AREA } from '@hermes/plugin-sdk'
import { useState, useEffect, useRef } from 'react'
import { jsx } from 'react/jsx-runtime'

const title = '模型指纹检测'
const path = '/dubias'
const h = (type, props, ...children) => jsx(type, children.length ? { ...props, children: children.length === 1 ? children[0] : children } : { ...props }, props?.key)
const css = `
.db-page{flex:1;min-height:0;overflow:auto;font-size:14px;line-height:1.65;--line:var(--ui-border,currentColor);--muted:var(--ui-text-secondary,inherit);--accent:light-dark(#086856,#6addc4)}
.db-page main{max-width:1000px;padding:30px clamp(16px,4vw,52px);margin:auto}
.db-page h1{font-size:24px;font-weight:650;letter-spacing:.02em}
.db-page h2{font-size:16px;font-weight:600;margin:22px 0 10px}
.db-page p,.db-page small,.db-page summary{color:var(--muted);font-size:13px}
.db-page section{border:1px solid var(--line);border-radius:14px;padding:16px;margin-top:16px}
.db-page .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(230px,100%),1fr));gap:8px}
.db-page .row,.db-page label{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
.db-page .row{justify-content:space-between;margin:12px 0}
.db-page .choice,.db-page select,.db-page button{padding:7px 12px;border:1px solid var(--line);border-radius:9px;cursor:pointer;font:inherit;color:inherit;background:transparent}
.db-page .choice:has(:checked){border-color:var(--accent);background:color-mix(in srgb,var(--accent) 7%,transparent)}
.db-page .choice span{flex:1;min-width:0;overflow-wrap:anywhere}
.db-page input,.db-page progress{accent-color:var(--accent)}
.db-page progress{width:100%;height:8px}
.db-page button.primary{background:var(--accent);color:light-dark(white,#103027);border:none;font-weight:600;padding:9px 20px}
.db-page button:disabled{opacity:.45;cursor:default}
.db-page table{width:100%;text-align:left;font-size:13px;border-collapse:collapse}
.db-page td,.db-page th{padding:10px 8px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}
.db-page th{white-space:nowrap;color:var(--muted);font-weight:500}
.db-page summary{cursor:pointer}
.db-page strong{color:var(--accent)}
.db-page .error{color:light-dark(#a14219,#ffb896)}
.db-page ol{padding-left:22px;list-style:decimal;max-height:200px;overflow:auto}
`

const percent = value => typeof value === 'number' ? (value*100).toFixed(2)+'%' : ''

function result(row) {
  if (row.decision) {
    const state = {scored:'已评分',partial:'部分样本排名',not_model:'未通过模型序列检查',unscorable:'样本不足或无法评分'}
    return h('div',{},
      row.status === 'ranked' ? h('div',{},
        h('strong',{},row.candidates[0]),'  ',percent(row.probability) || '未提供概率',
        h('details',{},h('summary',{},'查看 '+row.candidates.length+' 个候选'),
          h('ol',{},...row.candidates.map((name,i)=>h('li',{key:i},name,'  ',percent(row.probabilities[i]))))))
        : h('div',{},'Dubias 未生成排名',row.reason && h('p',{},row.reason)),
      h('small',{},state[row.decision],' (',row.decision,') · 采用 ',row.used_outputs,'/3'),
      h('p',{},'参考库版本 ',row.built_at))
  }
  // Earlier history records contain preformatted percentages.
  if (row.status === 'failed') return h('span',{className:'error'},row.error)
  if (row.status === 'unranked') return 'Dubias 未生成排名'
  return h('div',{},h('strong',{},row.candidates[0]),'  ',row.confidence || '',
    h('details',{},h('summary',{},'查看 '+row.candidates.length+' 个候选'),
      h('ol',{},...row.candidates.map((name,i)=>h('li',{key:i},name,'  ',row.scores?.[i])))))
}

function table(rows) {
  if (!rows.length) return h('p',{},'暂无检测记录')
  return h('div',{style:{overflowX:'auto'}},h('table',{},
    h('thead',{},h('tr',{},...['时间 / 轮次','渠道 / 目标模型','Dubias 首位候选 / 库内概率'].map(t=>h('th',{key:t},t)))),
    h('tbody',{},...rows.map((r,i)=>h('tr',{key:i},
      h('td',{},new Date(r.time*1000).toLocaleString('zh-CN'),h('p',{},'第 '+r.round+' 轮')),
      h('td',{},r.provider,h('p',{},r.model)),h('td',{},result(r)))))))
}

function Page({ctx}) {
  const [data,setData] = useState({channels:[],history:[]})
  const [ids,select] = useState([])
  const [rounds,setRounds] = useState(1)
  const [agree,accept] = useState(false)
  const [busy,setBusy] = useState(false)
  const [error,report] = useState('')
  const [filter,choose] = useState('')
  const [query,search] = useState('')
  const groups = new Map()
  const term = query.trim().toLowerCase()
  for (const c of data.channels) {
    if (!(c.provider+' '+c.model).toLowerCase().includes(term)) continue
    if (!groups.has(c.provider)) groups.set(c.provider,[])
    groups.get(c.provider).push(c)
  }
  const serial = useRef(0)
  const job = data.job
  const locked = busy || job?.running || false
  async function load() {
    const n = ++serial.current
    try {
      const state = await ctx.rest('/state')
      if (n === serial.current) {
        setData(state)
        select(old=>old.filter(id=>state.channels.some(c=>c.id===id)))
        report('')
      }
    } catch {
      if (n === serial.current) report('读取失败，请检查插件后端并刷新。')
    }
  }
  useEffect(()=>{load();return ()=>{serial.current++}},[])
  useEffect(()=>{
    if (!job?.running) return
    const timer = setTimeout(load,1500)
    return ()=>clearTimeout(timer)
  },[job])
  async function start() {
    if (locked || !agree || !ids.length) return
    setBusy(true)
    accept(false)
    try {
      await ctx.rest('/run',{method:'POST',body:{ids,rounds,accepted:true}})
      await load()
    } catch {report('未确认启动状态，请先刷新查看进度，避免重复计费。')}
    finally {setBusy(false)}
  }
  const providers = [...new Set(data.history.map(r=>r.provider))]
  return h('div',{className:'db-page'},h('style',{},css),h('main',{},
    h('div',{className:'row'},h('h1',{},title),h('button',{onClick:load},'刷新')),
    h('p',{},'每个目标独立检测。Dubias SDK 在本地分析数字回复，插件不判定目标模型身份。'),
    error && h('p',{role:'alert',className:'error'},error),
    h('section',{},
      h('div',{className:'row'},h('b',{},'选择渠道与目标模型'),h('label',{},'每项轮数',
        h('select',{disabled:locked,value:rounds,onChange:e=>setRounds(Number(e.target.value))},
          ...Array.from({length:10},(_,i)=>h('option',{key:i,value:i+1},i+1))))),
      h('input',{type:'search',className:'choice','aria-label':'搜索渠道或模型',placeholder:'搜索渠道或模型',
        value:query,onChange:e=>search(e.target.value || '')}),
      h('div',{style:{maxHeight:'45vh',overflowY:'auto'}},...[...groups].map(([provider,items])=>
        h('div',{key:provider},h('h2',{},provider+' · '+items.length),
          h('div',{className:'grid'},...items.map(c=>h('label',{key:c.id,className:'choice'},
            h('input',{type:'checkbox',checked:ids.includes(c.id),disabled:locked,
              onChange:e=>select(e.target.checked?[...ids,c.id]:ids.filter(id=>id!==c.id))}),
            h('span',{},c.model))))))),
      !!data.channels.length && !groups.size && h('p',{},'没有匹配的渠道或模型'),
      !data.channels.length && h('p',{},'未发现可选渠道，请检查 Hermes 中的 HTTPS 端点与模型配置。'),
      h('h2',{},'运行须知'),
      h('p',{},'结果仅供研究参考。排名可能出错，不能证明模型真伪，也不评价服务商。请勿仅据此指控、投诉或索赔。部分样本也可能产生排名，未提供概率时仅展示顺序。'),
      h('p',{},'首次检测或缓存损坏时需联网下载参考库。距上次检查满 24 小时后，下次检测先使用缓存，后台尝试刷新，成功后供后续检测使用。'),
      h('p',{},'每轮只向选中渠道逐条原样发送 SDK 的 3 道题。回复仅在本地分析，历史不保存原文。按渠道费率和实际用量计费，失败也可能产生费用。失败不重试，后续轮次继续。关闭页面不会取消批次。'),
      h('div',{className:'row'},h('label',{},h('input',{type:'checkbox',disabled:locked,checked:agree,onChange:e=>accept(e.target.checked)}),'我已阅读运行须知并确认费用'),
        h('strong',{},ids.length+' 项 × '+rounds+' 轮 · 最多 '+ids.length*rounds*3+' 次模型请求'),
        h('button',{className:'primary',disabled:locked||!agree||!ids.length||ids.length>20,onClick:start},locked?'检测中…':'开始检测')),
      ids.length>20 && h('p',{className:'error'},'单批最多选择 20 项。')),
    job && h('section',{},h('div',{className:'row','aria-live':'polite'},
      h('b',{},job.running?'正在检测':'最近一批'),job.results.length+' / '+job.total+' 轮 · 已尝试 '+job.requests+' 次请求'),
      h('progress',{value:job.results.length,max:job.total}),
      job.current && h('p',{},job.current.provider+' · '+job.current.model+' · 第 '+job.current.round+' 轮'),
      job.warning && h('p',{className:'error'},job.warning),table(job.results)),
    h('div',{className:'row'},h('h2',{},'检测记录'),h('select',{'aria-label':'筛选渠道',value:filter,onChange:e=>choose(e.target.value)},
      h('option',{value:''},'全部渠道'),...providers.map(p=>h('option',{key:p,value:p},p)))),
    h('p',{},'最近 500 条本地记录。概率仅表示 Dubias 参考库内的相对可能性。'),
    table(data.history.filter(r=>!filter||r.provider===filter))))
}

export default {
  id:'dubias', name:title,
  register(ctx) {
    ctx.registerMany([
      {id:'nav',area:SIDEBAR_NAV_AREA,data:{path,label:title,codicon:'beaker'}},
      {id:'page',area:ROUTES_AREA,data:{path},render:()=>jsx(Page,{ctx})}
    ])
  }
}
