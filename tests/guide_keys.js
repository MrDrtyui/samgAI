// Exercise the packaged page's actual event handlers in a minimal DOM.
// No GUI, audio, participant, NVDA or model. Run with node tests/guide_keys.js.
const fs = require('node:fs')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const html = fs.readFileSync(require('node:path').join(__dirname,'../index.html'),'utf8')
let focused, pressed, walker=0
const elements = {}
const labels = [], guideButtons = [], sent=[]
for (const m of html.matchAll(/<([a-z]+)\b([^>]*)>/ig)) {
  const [,tag,attrs]=m
  const id = attrs.match(/\bid="([^"]+)"/)?.[1]
  const action = attrs.match(/\bdata-guide="([^"]+)"/)?.[1]
  const el = {
    tag,id, disabled:/\bdisabled\b/.test(attrs),hidden:/\bhidden\b/.test(attrs),
    dataset:{guide:action},children:[],textContent:'',value:'',
    focus(){focused=this},
    replaceChildren(...children){this.children=children},
    setAttribute(k,v){this[k]=v},
    matches(selector){return selector.split(',').some(s=>s===tag || s==='[data-guide]'&&action)}
  }
  if(id)elements[id]=el
  if(action){
    guideButtons.push(el)
    labels.push({nodeValue:html.slice(m.index+m[0].length).split('<')[0]})
  }
}
const ctx={
  document:{
    body:{},documentElement:{},getElementById:id=>elements[id],
    querySelectorAll:q=>q==='[data-guide]'?guideButtons:[],
    createTreeWalker:()=>({nextNode(){this.currentNode=labels[walker++];return !!this.currentNode}}),
    addEventListener:(k,f)=>{if(k==='keydown')pressed=f}
  },
  window:{webkit:{messageHandlers:{bridge:{postMessage:e=>sent.push(e)}}},scrollTo(){}},
  NodeFilter:{SHOW_TEXT:4},setTimeout:()=>0,clearTimeout(){},
}
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0],ctx)
const page=ctx.receive
const key=(key,more={})=>pressed({key,code:key,target:elements.talk,preventDefault(){},...more})
function last(expected){assert.deepEqual(JSON.parse(JSON.stringify(sent.at(-1))),expected)}
page({admin:false,mode:'demo',version:1,guide:false,guideStep:4,mute:false,status:'Готово'})
assert.equal(elements.training.hidden,false)
key('1')
key('0')
last({op:'query',q:'Қазақша'})
page({lang:'kk',action:'switch'})
last({op:'guide',value:'start',step:4})
assert.match(labels[0].nodeValue,/Тапсырмаларды бастау/)
page({guide:true,guideStep:5,guideReady:false,guideConsent:false,guideText:'Тапсырма'})
assert.equal(elements.guideText.textContent,'Тапсырма')
assert.equal(elements.guideSave.hidden,true)
assert.equal(elements.guideYes.disabled,true)
assert.equal(elements.training.open,true)
assert.equal(focused,elements.talk)
const before=sent.length
key('5')
key('4',{repeat:true})
key('0',{repeat:true})
key('6',{repeat:true})
assert.equal(sent.length,before)
key('0')
last({op:'guide',value:'repeat',step:5})
key('4',{target:elements.q})
last({op:'touch'})
key('5',{target:elements.pw})
last({op:'touch'})
key('4')
last({op:'guide',value:'fail',step:5})
page({guide:true,guideStep:8,guideReady:true,guideConsent:false,guideText:'Қалай?'})
assert.equal(elements.guideYes.disabled,false)
key('3')
last({op:'guide',value:'pass',step:8})
page({status:'Читаю',guide:true,guideStep:9,guideReady:false,guideConsent:true,guideText:'Келісесіз бе?'})
assert.equal(elements.guideSave.hidden,false)
assert.equal(elements.guideSave.disabled,true)
assert.equal(elements.guideNo.hidden,true)
assert.equal(elements.guideYes.hidden,true)
key('5')
last({op:'guide',value:'pass',step:8})
page({status:'Готово'})
assert.equal(elements.guideSave.disabled,false)
key('5',{repeat:true})
last({op:'guide',value:'pass',step:8})
key('5')
last({op:'guide',value:'save',step:9})
page({guide:false,guideStep:10,guideReady:false,guideConsent:false})
assert.equal(elements.guideText.textContent,'')
assert.equal(elements.scores.hidden,true)
key('0')
last({op:'guide',value:'start',step:10})
page({guide:true,guideStep:11,guideReady:false,guideConsent:false,guideText:'Задание 1'})
key('6')
last({op:'guide',value:'cancel',step:11})
page({guide:false,mode:'work',guideStep:12})
key('0')
last({op:'touch'})
assert.equal(elements.training.hidden,true)
console.log('Guide hotkeys, repeated presses, typing, focus, language and consent guards OK')
