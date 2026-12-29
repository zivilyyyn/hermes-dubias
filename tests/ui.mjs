import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'
const src=readFileSync('dubias/desktop/plugin.js','utf8')
const hooks=[], effects=[]
let cursor=0, registrations, posted
const jsx=(type,props)=>({type,props})
const useState=v=>{
  const i=cursor++
  hooks[i]??=v
  return [hooks[i],x=>{hooks[i]=typeof x==='function'?x(hooks[i]):x}]
}
const useRef=v=>useState({current:v})[0]
const useEffect=f=>effects.push(f)
const plugin=Function('SIDEBAR_NAV_AREA','ROUTES_AREA','useState','useEffect','useRef','jsx',
  src.replace(/^import .*$/gm,'').replace('export default','return'))('nav','routes',useState,useEffect,useRef,jsx)
const item={id:'a',provider:'west',model:'demo'}
plugin.register({registerMany:r=>registrations=r,rest:async(path,opt)=>{
  if(path==='/run') posted=opt
  else {assert.equal(path,'/state');return {channels:[item],history:[{...item,time:1,status:'unranked'}]}}
}})
assert.deepEqual(registrations.map(r=>[r.area,r.data.path]),[['nav','/dubias'],['routes','/dubias']])
assert.equal(registrations[0].data.label,'模型指纹检测')
const page=registrations[1].render()
function render(){
  cursor=0
  const tree=page.type(page.props)
  const nodes=[]
  function walk(n){
    if(Array.isArray(n)) n.forEach(walk)
    else if(n?.props){nodes.push(n);walk(n.props.children)}
  }
  walk(tree)
  return nodes
}
render()
effects[0]()
await new Promise(resolve=>setImmediate(resolve))
const nodes=render()
assert.match(JSON.stringify(nodes),/未生成排名/)
assert.equal(posted,undefined)
assert.equal(nodes.find(n=>n.props.className==='primary').props.disabled,true)
const search=render().find(n=>n.props.type==='search')
search.props.onChange({target:{value:'absent'}})
assert.match(JSON.stringify(render()),/没有匹配/)
search.props.onChange({target:{value:'DEMO'}})
assert.equal(render().filter(n=>n.props.className==='choice' && n.type==='label').length,1)
render().filter(n=>n.props.type==='checkbox').forEach(n=>n.props.onChange({target:{checked:true}}))
const button=render().find(n=>n.props.className==='primary')
assert.equal(button.props.disabled,false)
await button.props.onClick()
assert.deepEqual(posted,{method:'POST',body:{ids:['a'],rounds:1,accepted:true}})
console.log('OK · desktop registration, render, consent and REST')
