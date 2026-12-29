import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'
import {jsx} from 'react/jsx-runtime'
import {useState,useEffect,useRef} from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const src=readFileSync('dubias/desktop/plugin.js','utf8')
const plugin=Function('SIDEBAR_NAV_AREA','ROUTES_AREA','useState','useEffect','useRef','jsx',
  src.replace(/^import .*$/gm,'').replace('export default','return'))('nav','routes',v=>useState(v?.channels && initial || v),useEffect,useRef,jsx)
let registrations, initial
plugin.register({registerMany:r=>registrations=r,rest:async()=>{throw new Error('no requests')}})
assert.deepEqual(registrations.map(r=>[r.area,r.data.path]),[['nav','/dubias'],['routes','/dubias']])
const html=renderToStaticMarkup(registrations[1].render())
assert.match(html,/模型指纹检测/)
assert.match(html,/未发现可选渠道/)
assert.doesNotMatch(html,/children/)
assert.match(html,/搜索渠道或模型/)

initial={channels:Array.from({length:240},(_,i)=>({id:String(i),provider:i%2?'deepseek':'opencode-go',model:'model-'+i})),history:[]}
const full=renderToStaticMarkup(registrations[1].render())
assert.match(full,/deepseek · 120/)
assert.match(full,/opencode-go · 120/)
assert.match(full,/model-239/)
assert.equal(full.match(/type="checkbox"/g).length,241)
console.log('OK · real React render with empty and grouped inventories')

const target={...initial.channels[0],time:1,round:1}
const ranked={...target,status:'ranked',candidates:['site-first',target.model],scores:['81.20%','18.80%'],confidence:'81.20%'}
initial.job={running:false,total:1,requests:3,results:[ranked]}
initial.history=[{...target,status:'unranked',candidates:[]},ranked]
const results=renderToStaticMarkup(registrations[1].render())
assert.equal(results.match(/<strong>site-first<\/strong>\s+81\.20%/g)?.length,2)
assert.equal(results.match(/<li>site-first\s+81\.20%<\/li><li>model-0\s+18\.80%<\/li>/g)?.length,2)
assert.match(results,/Dubias 未生成排名/)
assert.match(results,/目标模型/)
assert.match(results,/检测记录/)
assert.doesNotMatch(results,/声明模型|对比|比对|一致|不符|无法判断/)
console.log('OK · independent Dubias rankings and no ranking')

const partial={...target,status:'ranked',decision:'partial',used_outputs:1,built_at:'build-A',
  candidates:['partial-first'],probability:null,probabilities:[null]}
initial.job=null
initial.history=[partial,{...partial,status:'unranked',decision:'not_model',candidates:[]}]
const native=renderToStaticMarkup(registrations[1].render())
for(const phrase of ['部分','未提供概率','build-A','not_model','本地','24 小时','partial-first'])
  assert.ok(native.includes(phrase),phrase)
assert.doesNotMatch(native,/null%|NaN%|网站声明/)
