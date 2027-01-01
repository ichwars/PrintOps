import{i as e}from"./rolldown-runtime-COiEfhsA.js";import{n as t,t as n}from"./jsx-runtime-CItBDpmr.js";import{o as r,s as i}from"./Select-DUKa3fa-.js";import{t as a}from"./useTranslation-DsawdRw7.js";import{C as o,t as s}from"./client-BIMA4ZFl.js";import{t as c}from"./createLucideIcon-B5rIwTYX.js";import{C as l,_ as u,m as d,o as f}from"./ui-EIqfl1d4.js";import{a as p,i as m}from"./ToastContext-DGAxRZM5.js";import{t as h}from"./circle-x-B_z1u2Re.js";import{t as g}from"./file-BGZixuZu.js";import{t as _}from"./loader-circle-D6mCH-7O.js";import{t as v}from"./Button-DLWoTZJ6.js";import"./Button-DrZuvVH4.js";import{En as y,Mt as b,Xt as x,ht as S,qt as C}from"./index-XLVAM2EZ.js";import{A as w,B as T,C as E,D,E as O,F as k,G as A,H as j,I as M,L as ee,M as te,N as ne,O as N,P as re,R as ie,S as ae,T as P,U as F,V as oe,W as I,_ as se,a as L,b as ce,c as R,d as z,f as B,g as V,h as le,i as ue,j as de,k as H,l as fe,m as pe,o as U,p as W,s as me,u as he,v as ge,w as _e,x as ve,y as ye,z as be}from"./ModelViewer-LrdWfyKb.js";var xe=c(`file-exclamation-point`,[[`path`,{d:`M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z`,key:`1oefj6`}],[`path`,{d:`M12 9v4`,key:`juzpu7`}],[`path`,{d:`M12 17h.01`,key:`p32p05`}]]),G=e(t(),1),Se=class e{constructor(t,n,r,i,a=`div`){this.parent=t,this.object=n,this.property=r,this._disabled=!1,this._hidden=!1,this.initialValue=this.getValue(),this.domElement=document.createElement(a),this.domElement.classList.add(`controller`),this.domElement.classList.add(i),this.$name=document.createElement(`div`),this.$name.classList.add(`name`),e.nextNameID=e.nextNameID||0,this.$name.id=`lil-gui-name-${++e.nextNameID}`,this.$widget=document.createElement(`div`),this.$widget.classList.add(`widget`),this.$disable=this.$widget,this.domElement.appendChild(this.$name),this.domElement.appendChild(this.$widget),this.domElement.addEventListener(`keydown`,e=>e.stopPropagation()),this.domElement.addEventListener(`keyup`,e=>e.stopPropagation()),this.parent.children.push(this),this.parent.controllers.push(this),this.parent.$children.appendChild(this.domElement),this._listenCallback=this._listenCallback.bind(this),this.name(r)}name(e){return this._name=e,this.$name.textContent=e,this}onChange(e){return this._onChange=e,this}_callOnChange(){this.parent._callOnChange(this),this._onChange!==void 0&&this._onChange.call(this,this.getValue()),this._changed=!0}onFinishChange(e){return this._onFinishChange=e,this}_callOnFinishChange(){this._changed&&(this.parent._callOnFinishChange(this),this._onFinishChange!==void 0&&this._onFinishChange.call(this,this.getValue())),this._changed=!1}reset(){return this.setValue(this.initialValue),this._callOnFinishChange(),this}enable(e=!0){return this.disable(!e)}disable(e=!0){return e===this._disabled||(this._disabled=e,this.domElement.classList.toggle(`disabled`,e),this.$disable.toggleAttribute(`disabled`,e)),this}show(e=!0){return this._hidden=!e,this.domElement.style.display=this._hidden?`none`:``,this}hide(){return this.show(!1)}options(e){let t=this.parent.add(this.object,this.property,e);return t.name(this._name),this.destroy(),t}min(e){return this}max(e){return this}step(e){return this}decimals(e){return this}listen(e=!0){return this._listening=e,this._listenCallbackID!==void 0&&(cancelAnimationFrame(this._listenCallbackID),this._listenCallbackID=void 0),this._listening&&this._listenCallback(),this}_listenCallback(){this._listenCallbackID=requestAnimationFrame(this._listenCallback);let e=this.save();e!==this._listenPrevValue&&this.updateDisplay(),this._listenPrevValue=e}getValue(){return this.object[this.property]}setValue(e){return this.getValue()!==e&&(this.object[this.property]=e,this._callOnChange(),this.updateDisplay()),this}updateDisplay(){return this}load(e){return this.setValue(e),this._callOnFinishChange(),this}save(){return this.getValue()}destroy(){this.listen(!1),this.parent.children.splice(this.parent.children.indexOf(this),1),this.parent.controllers.splice(this.parent.controllers.indexOf(this),1),this.parent.$children.removeChild(this.domElement)}},Ce=class extends Se{constructor(e,t,n){super(e,t,n,`boolean`,`label`),this.$input=document.createElement(`input`),this.$input.setAttribute(`type`,`checkbox`),this.$input.setAttribute(`aria-labelledby`,this.$name.id),this.$widget.appendChild(this.$input),this.$input.addEventListener(`change`,()=>{this.setValue(this.$input.checked),this._callOnFinishChange()}),this.$disable=this.$input,this.updateDisplay()}updateDisplay(){return this.$input.checked=this.getValue(),this}};function we(e){let t,n;return(t=e.match(/(#|0x)?([a-f0-9]{6})/i))?n=t[2]:(t=e.match(/rgb\(\s*(\d*)\s*,\s*(\d*)\s*,\s*(\d*)\s*\)/))?n=parseInt(t[1]).toString(16).padStart(2,0)+parseInt(t[2]).toString(16).padStart(2,0)+parseInt(t[3]).toString(16).padStart(2,0):(t=e.match(/^#?([a-f0-9])([a-f0-9])([a-f0-9])$/i))&&(n=t[1]+t[1]+t[2]+t[2]+t[3]+t[3]),n?`#`+n:!1}var Te={isPrimitive:!0,match:e=>typeof e==`string`,fromHexString:we,toHexString:we},Ee={isPrimitive:!0,match:e=>typeof e==`number`,fromHexString:e=>parseInt(e.substring(1),16),toHexString:e=>`#`+e.toString(16).padStart(6,0)},De=[Te,Ee,{isPrimitive:!1,match:e=>Array.isArray(e),fromHexString(e,t,n=1){let r=Ee.fromHexString(e);t[0]=(r>>16&255)/255*n,t[1]=(r>>8&255)/255*n,t[2]=(r&255)/255*n},toHexString([e,t,n],r=1){r=255/r;let i=e*r<<16^t*r<<8^(n*r|0);return Ee.toHexString(i)}},{isPrimitive:!1,match:e=>Object(e)===e,fromHexString(e,t,n=1){let r=Ee.fromHexString(e);t.r=(r>>16&255)/255*n,t.g=(r>>8&255)/255*n,t.b=(r&255)/255*n},toHexString({r:e,g:t,b:n},r=1){r=255/r;let i=e*r<<16^t*r<<8^(n*r|0);return Ee.toHexString(i)}}];function Oe(e){return De.find(t=>t.match(e))}var ke=class extends Se{constructor(e,t,n,r){super(e,t,n,`color`),this.$input=document.createElement(`input`),this.$input.setAttribute(`type`,`color`),this.$input.setAttribute(`tabindex`,-1),this.$input.setAttribute(`aria-labelledby`,this.$name.id),this.$text=document.createElement(`input`),this.$text.setAttribute(`type`,`text`),this.$text.setAttribute(`spellcheck`,`false`),this.$text.setAttribute(`aria-labelledby`,this.$name.id),this.$display=document.createElement(`div`),this.$display.classList.add(`display`),this.$display.appendChild(this.$input),this.$widget.appendChild(this.$display),this.$widget.appendChild(this.$text),this._format=Oe(this.initialValue),this._rgbScale=r,this._initialValueHexString=this.save(),this._textFocused=!1,this.$input.addEventListener(`input`,()=>{this._setValueFromHexString(this.$input.value)}),this.$input.addEventListener(`blur`,()=>{this._callOnFinishChange()}),this.$text.addEventListener(`input`,()=>{let e=we(this.$text.value);e&&this._setValueFromHexString(e)}),this.$text.addEventListener(`focus`,()=>{this._textFocused=!0,this.$text.select()}),this.$text.addEventListener(`blur`,()=>{this._textFocused=!1,this.updateDisplay(),this._callOnFinishChange()}),this.$disable=this.$text,this.updateDisplay()}reset(){return this._setValueFromHexString(this._initialValueHexString),this}_setValueFromHexString(e){if(this._format.isPrimitive){let t=this._format.fromHexString(e);this.setValue(t)}else this._format.fromHexString(e,this.getValue(),this._rgbScale),this._callOnChange(),this.updateDisplay()}save(){return this._format.toHexString(this.getValue(),this._rgbScale)}load(e){return this._setValueFromHexString(e),this._callOnFinishChange(),this}updateDisplay(){return this.$input.value=this._format.toHexString(this.getValue(),this._rgbScale),this._textFocused||(this.$text.value=this.$input.value.substring(1)),this.$display.style.backgroundColor=this.$input.value,this}},Ae=class extends Se{constructor(e,t,n){super(e,t,n,`function`),this.$button=document.createElement(`button`),this.$button.appendChild(this.$name),this.$widget.appendChild(this.$button),this.$button.addEventListener(`click`,e=>{e.preventDefault(),this.getValue().call(this.object),this._callOnChange()}),this.$button.addEventListener(`touchstart`,()=>{},{passive:!0}),this.$disable=this.$button}},je=class extends Se{constructor(e,t,n,r,i,a){super(e,t,n,`number`),this._initInput(),this.min(r),this.max(i);let o=a!==void 0;this.step(o?a:this._getImplicitStep(),o),this.updateDisplay()}decimals(e){return this._decimals=e,this.updateDisplay(),this}min(e){return this._min=e,this._onUpdateMinMax(),this}max(e){return this._max=e,this._onUpdateMinMax(),this}step(e,t=!0){return this._step=e,this._stepExplicit=t,this}updateDisplay(){let e=this.getValue();if(this._hasSlider){let t=(e-this._min)/(this._max-this._min);t=Math.max(0,Math.min(t,1)),this.$fill.style.width=t*100+`%`}return this._inputFocused||(this.$input.value=this._decimals===void 0?e:e.toFixed(this._decimals)),this}_initInput(){this.$input=document.createElement(`input`),this.$input.setAttribute(`type`,`text`),this.$input.setAttribute(`aria-labelledby`,this.$name.id),window.matchMedia(`(pointer: coarse)`).matches&&(this.$input.setAttribute(`type`,`number`),this.$input.setAttribute(`step`,`any`)),this.$widget.appendChild(this.$input),this.$disable=this.$input;let e=()=>{let e=parseFloat(this.$input.value);isNaN(e)||(this._stepExplicit&&(e=this._snap(e)),this.setValue(this._clamp(e)))},t=e=>{let t=parseFloat(this.$input.value);isNaN(t)||(this._snapClampSetValue(t+e),this.$input.value=this.getValue())},n=e=>{e.key===`Enter`&&this.$input.blur(),e.code===`ArrowUp`&&(e.preventDefault(),t(this._step*this._arrowKeyMultiplier(e))),e.code===`ArrowDown`&&(e.preventDefault(),t(this._step*this._arrowKeyMultiplier(e)*-1))},r=e=>{this._inputFocused&&(e.preventDefault(),t(this._step*this._normalizeMouseWheel(e)))},i=!1,a,o,s,c,l,u=e=>{a=e.clientX,o=s=e.clientY,i=!0,c=this.getValue(),l=0,window.addEventListener(`mousemove`,d),window.addEventListener(`mouseup`,f)},d=e=>{if(i){let t=e.clientX-a,n=e.clientY-o;Math.abs(n)>5?(e.preventDefault(),this.$input.blur(),i=!1,this._setDraggingStyle(!0,`vertical`)):Math.abs(t)>5&&f()}if(!i){let t=e.clientY-s;l-=t*this._step*this._arrowKeyMultiplier(e),c+l>this._max?l=this._max-c:c+l<this._min&&(l=this._min-c),this._snapClampSetValue(c+l)}s=e.clientY},f=()=>{this._setDraggingStyle(!1,`vertical`),this._callOnFinishChange(),window.removeEventListener(`mousemove`,d),window.removeEventListener(`mouseup`,f)};this.$input.addEventListener(`input`,e),this.$input.addEventListener(`keydown`,n),this.$input.addEventListener(`wheel`,r,{passive:!1}),this.$input.addEventListener(`mousedown`,u),this.$input.addEventListener(`focus`,()=>{this._inputFocused=!0}),this.$input.addEventListener(`blur`,()=>{this._inputFocused=!1,this.updateDisplay(),this._callOnFinishChange()})}_initSlider(){this._hasSlider=!0,this.$slider=document.createElement(`div`),this.$slider.classList.add(`slider`),this.$fill=document.createElement(`div`),this.$fill.classList.add(`fill`),this.$slider.appendChild(this.$fill),this.$widget.insertBefore(this.$slider,this.$input),this.domElement.classList.add(`hasSlider`);let e=(e,t,n,r,i)=>(e-t)/(n-t)*(i-r)+r,t=t=>{let n=this.$slider.getBoundingClientRect(),r=e(t,n.left,n.right,this._min,this._max);this._snapClampSetValue(r)},n=e=>{this._setDraggingStyle(!0),t(e.clientX),window.addEventListener(`mousemove`,r),window.addEventListener(`mouseup`,i)},r=e=>{t(e.clientX)},i=()=>{this._callOnFinishChange(),this._setDraggingStyle(!1),window.removeEventListener(`mousemove`,r),window.removeEventListener(`mouseup`,i)},a=!1,o,s,c=e=>{e.preventDefault(),this._setDraggingStyle(!0),t(e.touches[0].clientX),a=!1},l=e=>{e.touches.length>1||(this._hasScrollBar?(o=e.touches[0].clientX,s=e.touches[0].clientY,a=!0):c(e),window.addEventListener(`touchmove`,u,{passive:!1}),window.addEventListener(`touchend`,d))},u=e=>{if(a){let t=e.touches[0].clientX-o,n=e.touches[0].clientY-s;Math.abs(t)>Math.abs(n)?c(e):(window.removeEventListener(`touchmove`,u),window.removeEventListener(`touchend`,d))}else e.preventDefault(),t(e.touches[0].clientX)},d=()=>{this._callOnFinishChange(),this._setDraggingStyle(!1),window.removeEventListener(`touchmove`,u),window.removeEventListener(`touchend`,d)},f=this._callOnFinishChange.bind(this),p;this.$slider.addEventListener(`mousedown`,n),this.$slider.addEventListener(`touchstart`,l,{passive:!1}),this.$slider.addEventListener(`wheel`,e=>{if(Math.abs(e.deltaX)<Math.abs(e.deltaY)&&this._hasScrollBar)return;e.preventDefault();let t=this._normalizeMouseWheel(e)*this._step;this._snapClampSetValue(this.getValue()+t),this.$input.value=this.getValue(),clearTimeout(p),p=setTimeout(f,400)},{passive:!1})}_setDraggingStyle(e,t=`horizontal`){this.$slider&&this.$slider.classList.toggle(`active`,e),document.body.classList.toggle(`lil-gui-dragging`,e),document.body.classList.toggle(`lil-gui-${t}`,e)}_getImplicitStep(){return this._hasMin&&this._hasMax?(this._max-this._min)/1e3:.1}_onUpdateMinMax(){!this._hasSlider&&this._hasMin&&this._hasMax&&(this._stepExplicit||this.step(this._getImplicitStep(),!1),this._initSlider(),this.updateDisplay())}_normalizeMouseWheel(e){let{deltaX:t,deltaY:n}=e;return Math.floor(e.deltaY)!==e.deltaY&&e.wheelDelta&&(t=0,n=-e.wheelDelta/120,n*=this._stepExplicit?1:10),t+-n}_arrowKeyMultiplier(e){let t=this._stepExplicit?1:10;return e.shiftKey?t*=10:e.altKey&&(t/=10),t}_snap(e){let t=Math.round(e/this._step)*this._step;return parseFloat(t.toPrecision(15))}_clamp(e){return e<this._min&&(e=this._min),e>this._max&&(e=this._max),e}_snapClampSetValue(e){this.setValue(this._clamp(this._snap(e)))}get _hasScrollBar(){let e=this.parent.root.$children;return e.scrollHeight>e.clientHeight}get _hasMin(){return this._min!==void 0}get _hasMax(){return this._max!==void 0}},Me=class extends Se{constructor(e,t,n,r){super(e,t,n,`option`),this.$select=document.createElement(`select`),this.$select.setAttribute(`aria-labelledby`,this.$name.id),this.$display=document.createElement(`div`),this.$display.classList.add(`display`),this.$select.addEventListener(`change`,()=>{this.setValue(this._values[this.$select.selectedIndex]),this._callOnFinishChange()}),this.$select.addEventListener(`focus`,()=>{this.$display.classList.add(`focus`)}),this.$select.addEventListener(`blur`,()=>{this.$display.classList.remove(`focus`)}),this.$widget.appendChild(this.$select),this.$widget.appendChild(this.$display),this.$disable=this.$select,this.options(r)}options(e){return this._values=Array.isArray(e)?e:Object.values(e),this._names=Array.isArray(e)?e:Object.keys(e),this.$select.replaceChildren(),this._names.forEach(e=>{let t=document.createElement(`option`);t.textContent=e,this.$select.appendChild(t)}),this.updateDisplay(),this}updateDisplay(){let e=this.getValue(),t=this._values.indexOf(e);return this.$select.selectedIndex=t,this.$display.textContent=t===-1?e:this._names[t],this}},Ne=class extends Se{constructor(e,t,n){super(e,t,n,`string`),this.$input=document.createElement(`input`),this.$input.setAttribute(`type`,`text`),this.$input.setAttribute(`spellcheck`,`false`),this.$input.setAttribute(`aria-labelledby`,this.$name.id),this.$input.addEventListener(`input`,()=>{this.setValue(this.$input.value)}),this.$input.addEventListener(`keydown`,e=>{e.code===`Enter`&&this.$input.blur()}),this.$input.addEventListener(`blur`,()=>{this._callOnFinishChange()}),this.$widget.appendChild(this.$input),this.$disable=this.$input,this.updateDisplay()}updateDisplay(){return this.$input.value=this.getValue(),this}},Pe=`.lil-gui {
  font-family: var(--font-family);
  font-size: var(--font-size);
  line-height: 1;
  font-weight: normal;
  font-style: normal;
  text-align: left;
  color: var(--text-color);
  user-select: none;
  -webkit-user-select: none;
  touch-action: manipulation;
  --background-color: #1f1f1f;
  --text-color: #ebebeb;
  --title-background-color: #111111;
  --title-text-color: #ebebeb;
  --widget-color: #424242;
  --hover-color: #4f4f4f;
  --focus-color: #595959;
  --number-color: #2cc9ff;
  --string-color: #a2db3c;
  --font-size: 11px;
  --input-font-size: 11px;
  --font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
  --font-family-mono: Menlo, Monaco, Consolas, "Droid Sans Mono", monospace;
  --padding: 4px;
  --spacing: 4px;
  --widget-height: 20px;
  --title-height: calc(var(--widget-height) + var(--spacing) * 1.25);
  --name-width: 45%;
  --slider-knob-width: 2px;
  --slider-input-width: 27%;
  --color-input-width: 27%;
  --slider-input-min-width: 45px;
  --color-input-min-width: 45px;
  --folder-indent: 7px;
  --widget-padding: 0 0 0 3px;
  --widget-border-radius: 2px;
  --checkbox-size: calc(0.75 * var(--widget-height));
  --scrollbar-width: 5px;
}
.lil-gui, .lil-gui * {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}
.lil-gui.root {
  width: var(--width, 245px);
  display: flex;
  flex-direction: column;
  background: var(--background-color);
}
.lil-gui.root > .title {
  background: var(--title-background-color);
  color: var(--title-text-color);
}
.lil-gui.root > .children {
  overflow-x: hidden;
  overflow-y: auto;
}
.lil-gui.root > .children::-webkit-scrollbar {
  width: var(--scrollbar-width);
  height: var(--scrollbar-width);
  background: var(--background-color);
}
.lil-gui.root > .children::-webkit-scrollbar-thumb {
  border-radius: var(--scrollbar-width);
  background: var(--focus-color);
}
@media (pointer: coarse) {
  .lil-gui.allow-touch-styles, .lil-gui.allow-touch-styles .lil-gui {
    --widget-height: 28px;
    --padding: 6px;
    --spacing: 6px;
    --font-size: 13px;
    --input-font-size: 16px;
    --folder-indent: 10px;
    --scrollbar-width: 7px;
    --slider-input-min-width: 50px;
    --color-input-min-width: 65px;
  }
}
.lil-gui.force-touch-styles, .lil-gui.force-touch-styles .lil-gui {
  --widget-height: 28px;
  --padding: 6px;
  --spacing: 6px;
  --font-size: 13px;
  --input-font-size: 16px;
  --folder-indent: 10px;
  --scrollbar-width: 7px;
  --slider-input-min-width: 50px;
  --color-input-min-width: 65px;
}
.lil-gui.autoPlace {
  max-height: 100%;
  position: fixed;
  top: 0;
  right: 15px;
  z-index: 1001;
}

.lil-gui .controller {
  display: flex;
  align-items: center;
  padding: 0 var(--padding);
  margin: var(--spacing) 0;
}
.lil-gui .controller.disabled {
  opacity: 0.5;
}
.lil-gui .controller.disabled, .lil-gui .controller.disabled * {
  pointer-events: none !important;
}
.lil-gui .controller > .name {
  min-width: var(--name-width);
  flex-shrink: 0;
  white-space: pre;
  padding-right: var(--spacing);
  line-height: var(--widget-height);
}
.lil-gui .controller .widget {
  position: relative;
  display: flex;
  align-items: center;
  width: 100%;
  min-height: var(--widget-height);
}
.lil-gui .controller.string input {
  color: var(--string-color);
}
.lil-gui .controller.boolean {
  cursor: pointer;
}
.lil-gui .controller.color .display {
  width: 100%;
  height: var(--widget-height);
  border-radius: var(--widget-border-radius);
  position: relative;
}
@media (hover: hover) {
  .lil-gui .controller.color .display:hover:before {
    content: " ";
    display: block;
    position: absolute;
    border-radius: var(--widget-border-radius);
    border: 1px solid #fff9;
    top: 0;
    right: 0;
    bottom: 0;
    left: 0;
  }
}
.lil-gui .controller.color input[type=color] {
  opacity: 0;
  width: 100%;
  height: 100%;
  cursor: pointer;
}
.lil-gui .controller.color input[type=text] {
  margin-left: var(--spacing);
  font-family: var(--font-family-mono);
  min-width: var(--color-input-min-width);
  width: var(--color-input-width);
  flex-shrink: 0;
}
.lil-gui .controller.option select {
  opacity: 0;
  position: absolute;
  width: 100%;
  max-width: 100%;
}
.lil-gui .controller.option .display {
  position: relative;
  pointer-events: none;
  border-radius: var(--widget-border-radius);
  height: var(--widget-height);
  line-height: var(--widget-height);
  max-width: 100%;
  overflow: hidden;
  word-break: break-all;
  padding-left: 0.55em;
  padding-right: 1.75em;
  background: var(--widget-color);
}
@media (hover: hover) {
  .lil-gui .controller.option .display.focus {
    background: var(--focus-color);
  }
}
.lil-gui .controller.option .display.active {
  background: var(--focus-color);
}
.lil-gui .controller.option .display:after {
  font-family: "lil-gui";
  content: "↕";
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  padding-right: 0.375em;
}
.lil-gui .controller.option .widget,
.lil-gui .controller.option select {
  cursor: pointer;
}
@media (hover: hover) {
  .lil-gui .controller.option .widget:hover .display {
    background: var(--hover-color);
  }
}
.lil-gui .controller.number input {
  color: var(--number-color);
}
.lil-gui .controller.number.hasSlider input {
  margin-left: var(--spacing);
  width: var(--slider-input-width);
  min-width: var(--slider-input-min-width);
  flex-shrink: 0;
}
.lil-gui .controller.number .slider {
  width: 100%;
  height: var(--widget-height);
  background: var(--widget-color);
  border-radius: var(--widget-border-radius);
  padding-right: var(--slider-knob-width);
  overflow: hidden;
  cursor: ew-resize;
  touch-action: pan-y;
}
@media (hover: hover) {
  .lil-gui .controller.number .slider:hover {
    background: var(--hover-color);
  }
}
.lil-gui .controller.number .slider.active {
  background: var(--focus-color);
}
.lil-gui .controller.number .slider.active .fill {
  opacity: 0.95;
}
.lil-gui .controller.number .fill {
  height: 100%;
  border-right: var(--slider-knob-width) solid var(--number-color);
  box-sizing: content-box;
}

.lil-gui-dragging .lil-gui {
  --hover-color: var(--widget-color);
}
.lil-gui-dragging * {
  cursor: ew-resize !important;
}

.lil-gui-dragging.lil-gui-vertical * {
  cursor: ns-resize !important;
}

.lil-gui .title {
  height: var(--title-height);
  line-height: calc(var(--title-height) - 4px);
  font-weight: 600;
  padding: 0 var(--padding);
  -webkit-tap-highlight-color: transparent;
  cursor: pointer;
  outline: none;
  text-decoration-skip: objects;
}
.lil-gui .title:before {
  font-family: "lil-gui";
  content: "▾";
  padding-right: 2px;
  display: inline-block;
}
.lil-gui .title:active {
  background: var(--title-background-color);
  opacity: 0.75;
}
@media (hover: hover) {
  body:not(.lil-gui-dragging) .lil-gui .title:hover {
    background: var(--title-background-color);
    opacity: 0.85;
  }
  .lil-gui .title:focus {
    text-decoration: underline var(--focus-color);
  }
}
.lil-gui.root > .title:focus {
  text-decoration: none !important;
}
.lil-gui.closed > .title:before {
  content: "▸";
}
.lil-gui.closed > .children {
  transform: translateY(-7px);
  opacity: 0;
}
.lil-gui.closed:not(.transition) > .children {
  display: none;
}
.lil-gui.transition > .children {
  transition-duration: 300ms;
  transition-property: height, opacity, transform;
  transition-timing-function: cubic-bezier(0.2, 0.6, 0.35, 1);
  overflow: hidden;
  pointer-events: none;
}
.lil-gui .children:empty:before {
  content: "Empty";
  padding: 0 var(--padding);
  margin: var(--spacing) 0;
  display: block;
  height: var(--widget-height);
  font-style: italic;
  line-height: var(--widget-height);
  opacity: 0.5;
}
.lil-gui.root > .children > .lil-gui > .title {
  border: 0 solid var(--widget-color);
  border-width: 1px 0;
  transition: border-color 300ms;
}
.lil-gui.root > .children > .lil-gui.closed > .title {
  border-bottom-color: transparent;
}
.lil-gui + .controller {
  border-top: 1px solid var(--widget-color);
  margin-top: 0;
  padding-top: var(--spacing);
}
.lil-gui .lil-gui .lil-gui > .title {
  border: none;
}
.lil-gui .lil-gui .lil-gui > .children {
  border: none;
  margin-left: var(--folder-indent);
  border-left: 2px solid var(--widget-color);
}
.lil-gui .lil-gui .controller {
  border: none;
}

.lil-gui label, .lil-gui input, .lil-gui button {
  -webkit-tap-highlight-color: transparent;
}
.lil-gui input {
  border: 0;
  outline: none;
  font-family: var(--font-family);
  font-size: var(--input-font-size);
  border-radius: var(--widget-border-radius);
  height: var(--widget-height);
  background: var(--widget-color);
  color: var(--text-color);
  width: 100%;
}
@media (hover: hover) {
  .lil-gui input:hover {
    background: var(--hover-color);
  }
  .lil-gui input:active {
    background: var(--focus-color);
  }
}
.lil-gui input:disabled {
  opacity: 1;
}
.lil-gui input[type=text],
.lil-gui input[type=number] {
  padding: var(--widget-padding);
  -moz-appearance: textfield;
}
.lil-gui input[type=text]:focus,
.lil-gui input[type=number]:focus {
  background: var(--focus-color);
}
.lil-gui input[type=checkbox] {
  appearance: none;
  width: var(--checkbox-size);
  height: var(--checkbox-size);
  border-radius: var(--widget-border-radius);
  text-align: center;
  cursor: pointer;
}
.lil-gui input[type=checkbox]:checked:before {
  font-family: "lil-gui";
  content: "✓";
  font-size: var(--checkbox-size);
  line-height: var(--checkbox-size);
}
@media (hover: hover) {
  .lil-gui input[type=checkbox]:focus {
    box-shadow: inset 0 0 0 1px var(--focus-color);
  }
}
.lil-gui button {
  outline: none;
  cursor: pointer;
  font-family: var(--font-family);
  font-size: var(--font-size);
  color: var(--text-color);
  width: 100%;
  height: var(--widget-height);
  text-transform: none;
  background: var(--widget-color);
  border-radius: var(--widget-border-radius);
  border: none;
}
@media (hover: hover) {
  .lil-gui button:hover {
    background: var(--hover-color);
  }
  .lil-gui button:focus {
    box-shadow: inset 0 0 0 1px var(--focus-color);
  }
}
.lil-gui button:active {
  background: var(--focus-color);
}

@font-face {
  font-family: "lil-gui";
  src: url("data:application/font-woff;charset=utf-8;base64,d09GRgABAAAAAAUsAAsAAAAACJwAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAABHU1VCAAABCAAAAH4AAADAImwmYE9TLzIAAAGIAAAAPwAAAGBKqH5SY21hcAAAAcgAAAD0AAACrukyyJBnbHlmAAACvAAAAF8AAACEIZpWH2hlYWQAAAMcAAAAJwAAADZfcj2zaGhlYQAAA0QAAAAYAAAAJAC5AHhobXR4AAADXAAAABAAAABMAZAAAGxvY2EAAANsAAAAFAAAACgCEgIybWF4cAAAA4AAAAAeAAAAIAEfABJuYW1lAAADoAAAASIAAAIK9SUU/XBvc3QAAATEAAAAZgAAAJCTcMc2eJxVjbEOgjAURU+hFRBK1dGRL+ALnAiToyMLEzFpnPz/eAshwSa97517c/MwwJmeB9kwPl+0cf5+uGPZXsqPu4nvZabcSZldZ6kfyWnomFY/eScKqZNWupKJO6kXN3K9uCVoL7iInPr1X5baXs3tjuMqCtzEuagm/AAlzQgPAAB4nGNgYRBlnMDAysDAYM/gBiT5oLQBAwuDJAMDEwMrMwNWEJDmmsJwgCFeXZghBcjlZMgFCzOiKOIFAB71Bb8AeJy1kjFuwkAQRZ+DwRAwBtNQRUGKQ8OdKCAWUhAgKLhIuAsVSpWz5Bbkj3dEgYiUIszqWdpZe+Z7/wB1oCYmIoboiwiLT2WjKl/jscrHfGg/pKdMkyklC5Zs2LEfHYpjcRoPzme9MWWmk3dWbK9ObkWkikOetJ554fWyoEsmdSlt+uR0pCJR34b6t/TVg1SY3sYvdf8vuiKrpyaDXDISiegp17p7579Gp3p++y7HPAiY9pmTibljrr85qSidtlg4+l25GLCaS8e6rRxNBmsnERunKbaOObRz7N72ju5vdAjYpBXHgJylOAVsMseDAPEP8LYoUHicY2BiAAEfhiAGJgZWBgZ7RnFRdnVJELCQlBSRlATJMoLV2DK4glSYs6ubq5vbKrJLSbGrgEmovDuDJVhe3VzcXFwNLCOILB/C4IuQ1xTn5FPilBTj5FPmBAB4WwoqAHicY2BkYGAA4sk1sR/j+W2+MnAzpDBgAyEMQUCSg4EJxAEAwUgFHgB4nGNgZGBgSGFggJMhDIwMqEAYAByHATJ4nGNgAIIUNEwmAABl3AGReJxjYAACIQYlBiMGJ3wQAEcQBEV4nGNgZGBgEGZgY2BiAAEQyQWEDAz/wXwGAAsPATIAAHicXdBNSsNAHAXwl35iA0UQXYnMShfS9GPZA7T7LgIu03SSpkwzYTIt1BN4Ak/gKTyAeCxfw39jZkjymzcvAwmAW/wgwHUEGDb36+jQQ3GXGot79L24jxCP4gHzF/EIr4jEIe7wxhOC3g2TMYy4Q7+Lu/SHuEd/ivt4wJd4wPxbPEKMX3GI5+DJFGaSn4qNzk8mcbKSR6xdXdhSzaOZJGtdapd4vVPbi6rP+cL7TGXOHtXKll4bY1Xl7EGnPtp7Xy2n00zyKLVHfkHBa4IcJ2oD3cgggWvt/V/FbDrUlEUJhTn/0azVWbNTNr0Ens8de1tceK9xZmfB1CPjOmPH4kitmvOubcNpmVTN3oFJyjzCvnmrwhJTzqzVj9jiSX911FjeAAB4nG3HMRKCMBBA0f0giiKi4DU8k0V2GWbIZDOh4PoWWvq6J5V8If9NVNQcaDhyouXMhY4rPTcG7jwYmXhKq8Wz+p762aNaeYXom2n3m2dLTVgsrCgFJ7OTmIkYbwIbC6vIB7WmFfAAAA==") format("woff");
}`;function Fe(e){let t=document.createElement(`style`);t.innerHTML=e;let n=document.querySelector(`head link[rel=stylesheet], head style`);n?document.head.insertBefore(t,n):document.head.appendChild(t)}var Ie=!1,Le=class e{constructor({parent:e,autoPlace:t=e===void 0,container:n,width:r,title:i=`Controls`,closeFolders:a=!1,injectStyles:o=!0,touchStyles:s=!0}={}){this.parent=e,this.root=e?e.root:this,this.children=[],this.controllers=[],this.folders=[],this._closed=!1,this._hidden=!1,this.domElement=document.createElement(`div`),this.domElement.classList.add(`lil-gui`),this.$title=document.createElement(`div`),this.$title.classList.add(`title`),this.$title.setAttribute(`role`,`button`),this.$title.setAttribute(`aria-expanded`,!0),this.$title.setAttribute(`tabindex`,0),this.$title.addEventListener(`click`,()=>this.openAnimated(this._closed)),this.$title.addEventListener(`keydown`,e=>{(e.code===`Enter`||e.code===`Space`)&&(e.preventDefault(),this.$title.click())}),this.$title.addEventListener(`touchstart`,()=>{},{passive:!0}),this.$children=document.createElement(`div`),this.$children.classList.add(`children`),this.domElement.appendChild(this.$title),this.domElement.appendChild(this.$children),this.title(i),this.parent?(this.parent.children.push(this),this.parent.folders.push(this),this.parent.$children.appendChild(this.domElement)):(this.domElement.classList.add(`root`),s&&this.domElement.classList.add(`allow-touch-styles`),!Ie&&o&&(Fe(Pe),Ie=!0),n?n.appendChild(this.domElement):t&&(this.domElement.classList.add(`autoPlace`),document.body.appendChild(this.domElement)),r&&this.domElement.style.setProperty(`--width`,r+`px`),this._closeFolders=a)}add(e,t,n,r,i){if(Object(n)===n)return new Me(this,e,t,n);let a=e[t];switch(typeof a){case`number`:return new je(this,e,t,n,r,i);case`boolean`:return new Ce(this,e,t);case`string`:return new Ne(this,e,t);case`function`:return new Ae(this,e,t)}console.error(`gui.add failed
	property:`,t,`
	object:`,e,`
	value:`,a)}addColor(e,t,n=1){return new ke(this,e,t,n)}addFolder(t){let n=new e({parent:this,title:t});return this.root._closeFolders&&n.close(),n}load(e,t=!0){return e.controllers&&this.controllers.forEach(t=>{t instanceof Ae||t._name in e.controllers&&t.load(e.controllers[t._name])}),t&&e.folders&&this.folders.forEach(t=>{t._title in e.folders&&t.load(e.folders[t._title])}),this}save(e=!0){let t={controllers:{},folders:{}};return this.controllers.forEach(e=>{if(!(e instanceof Ae)){if(e._name in t.controllers)throw Error(`Cannot save GUI with duplicate property "${e._name}"`);t.controllers[e._name]=e.save()}}),e&&this.folders.forEach(e=>{if(e._title in t.folders)throw Error(`Cannot save GUI with duplicate folder "${e._title}"`);t.folders[e._title]=e.save()}),t}open(e=!0){return this._setClosed(!e),this.$title.setAttribute(`aria-expanded`,!this._closed),this.domElement.classList.toggle(`closed`,this._closed),this}close(){return this.open(!1)}_setClosed(e){this._closed!==e&&(this._closed=e,this._callOnOpenClose(this))}show(e=!0){return this._hidden=!e,this.domElement.style.display=this._hidden?`none`:``,this}hide(){return this.show(!1)}openAnimated(e=!0){return this._setClosed(!e),this.$title.setAttribute(`aria-expanded`,!this._closed),requestAnimationFrame(()=>{let t=this.$children.clientHeight;this.$children.style.height=t+`px`,this.domElement.classList.add(`transition`);let n=e=>{e.target===this.$children&&(this.$children.style.height=``,this.domElement.classList.remove(`transition`),this.$children.removeEventListener(`transitionend`,n))};this.$children.addEventListener(`transitionend`,n);let r=e?this.$children.scrollHeight:0;this.domElement.classList.toggle(`closed`,!e),requestAnimationFrame(()=>{this.$children.style.height=r+`px`})}),this}title(e){return this._title=e,this.$title.textContent=e,this}reset(e=!0){return(e?this.controllersRecursive():this.controllers).forEach(e=>e.reset()),this}onChange(e){return this._onChange=e,this}_callOnChange(e){this.parent&&this.parent._callOnChange(e),this._onChange!==void 0&&this._onChange.call(this,{object:e.object,property:e.property,value:e.getValue(),controller:e})}onFinishChange(e){return this._onFinishChange=e,this}_callOnFinishChange(e){this.parent&&this.parent._callOnFinishChange(e),this._onFinishChange!==void 0&&this._onFinishChange.call(this,{object:e.object,property:e.property,value:e.getValue(),controller:e})}onOpenClose(e){return this._onOpenClose=e,this}_callOnOpenClose(e){this.parent&&this.parent._callOnOpenClose(e),this._onOpenClose!==void 0&&this._onOpenClose.call(this,e)}destroy(){this.parent&&(this.parent.children.splice(this.parent.children.indexOf(this),1),this.parent.folders.splice(this.parent.folders.indexOf(this),1)),this.domElement.parentElement&&this.domElement.parentElement.removeChild(this.domElement),Array.from(this.children).forEach(e=>e.destroy())}controllersRecursive(){let e=Array.from(this.controllers);return this.folders.forEach(t=>{e=e.concat(t.controllersRecursive())}),e}foldersRecursive(){let e=Array.from(this.folders);return this.folders.forEach(t=>{e=e.concat(t.foldersRecursive())}),e}};function Re(e,t,n,r){return new(n||=Promise)((function(i,a){function o(e){try{c(r.next(e))}catch(e){a(e)}}function s(e){try{c(r.throw(e))}catch(e){a(e)}}function c(e){var t;e.done?i(e.value):(t=e.value,t instanceof n?t:new n((function(e){e(t)}))).then(o,s)}c((r=r.apply(e,t||[])).next())}))}var ze=class e{constructor(e,t,n,r){this.size=e,this.width=t,this.height=n,this.charLength=r,this.chars=``}static parse(t){let n=t.split(` `),r=n[0],i=r.split(`x`);return new e(r,+i[0],+i[1],+n[1])}get src(){return`data:image/jpeg;base64,`+this.chars}get isValid(){return this.chars.length==this.charLength&&/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(this.chars)}},Be=class{constructor(e,t,n,r){this.src=e,this.gcode=t,this.params=n,this.comment=r}},Ve=class extends Be{constructor(e,t,n,r){super(e,t,n,r),this.params=n}},K=class extends Be{constructor(e,t,n,r){super(e,t,void 0,n),this.toolIndex=r}},He=class{constructor(e,t,n,r=0){this.layer=e,this.commands=t,this.lineNumber=n,this.height=r}},Ue=class{constructor(e){this.lines=[],this.preamble=new He(-1,[],0),this.layers=[],this.curZ=0,this.maxZ=0,this.metadata={thumbnails:{}},this.tolerance=0,this.tolerance=e??this.tolerance}parseGCode(e){let t=Array.isArray(e)?e:e.split(`
`);this.lines=this.lines.concat(t);let n=this.lines2commands(t);this.groupIntoLayers(n);let r=this.parseMetadata(n.filter((e=>e.comment))).thumbnails;for(let[e,t]of Object.entries(r))this.metadata.thumbnails[e]=t;return{layers:this.layers,metadata:this.metadata}}lines2commands(e){return e.map((e=>this.parseCommand(e)))}parseCommand(e,t=!0){let n=e.trim().split(`;`),r=n[0],i=t&&n[1]||void 0,a=r.split(/([a-zA-Z])/g).slice(1).map((e=>e.trim())),o=a.length?`${a[0]?.toLowerCase()}${a[1]}`:``,s=this.parseParams(a.slice(2));switch(o){case`g0`:case`g00`:case`g1`:case`g01`:case`g2`:case`g02`:case`g3`:case`g03`:return new Ve(e,o,s,i);case`t0`:return new K(e,o,i,0);case`t1`:return new K(e,o,i,1);case`t2`:return new K(e,o,i,2);case`t3`:return new K(e,o,i,3);case`t4`:return new K(e,o,i,4);case`t5`:return new K(e,o,i,5);case`t6`:return new K(e,o,i,6);case`t7`:return new K(e,o,i,7);default:return new Be(e,o,s,i)}}parseMove(e){return e.reduce(((e,t)=>{let n=t.charAt(0).toLowerCase();return n!=`x`&&n!=`y`&&n!=`z`&&n!=`e`&&n!=`r`&&n!=`f`&&n!=`i`&&n!=`j`||(e[n]=parseFloat(t.slice(1))),e}),{})}isAlpha(e){let t=e.charCodeAt(0);return t>=97&&t<=122||t>=65&&t<=90}parseParams(e){return e.reduce(((e,t,n,r)=>{if(n%2==0)return e;let i=r[n-1];return i=i.toLowerCase(),this.isAlpha(i)&&(e[i]=parseFloat(t)),e}),{})}groupIntoLayers(e){for(let t=0;t<e.length;t++){let n=e[t];if(n instanceof Ve){let e=n.params;if(e.z&&(this.curZ=e.z),(e.e??0)>0&&(e.x!=null||e.y!=null)&&Math.abs(this.curZ-(this.maxZ||-1/0))>this.tolerance){let e=Math.abs(this.curZ-this.maxZ);this.maxZ=this.curZ,this.layers.push(new He(this.layers.length,[],t,e))}}this.maxLayer.commands.push(n)}return this.layers}get maxLayer(){return this.layers[this.layers.length-1]??this.preamble}parseMetadata(e){let t={},n;for(let r of e){let e=r.comment;if(!e)continue;let i=e.indexOf(`thumbnail begin`),a=e.indexOf(`thumbnail end`);i>-1?n=ze.parse(e.slice(i+15).trim()):n&&(a==-1?n.chars+=e.trim():(n.isValid&&(t[n.size]=n),n=void 0))}return{thumbnails:t}}};Ue.prototype.parseGcode=Ue.prototype.parseGCode;var We={type:`change`},Ge={type:`start`},Ke={type:`end`},qe=new k,Je=new te,Ye=Math.cos(70*D.DEG2RAD),Xe=class extends le{constructor(e,t){super(),this.object=e,this.domElement=t,this.domElement.style.touchAction=`none`,this.enabled=!0,this.target=new F,this.cursor=new F,this.minDistance=0,this.maxDistance=1/0,this.minZoom=0,this.maxZoom=1/0,this.minTargetRadius=0,this.maxTargetRadius=1/0,this.minPolarAngle=0,this.maxPolarAngle=Math.PI,this.minAzimuthAngle=-1/0,this.maxAzimuthAngle=1/0,this.enableDamping=!1,this.dampingFactor=.05,this.enableZoom=!0,this.zoomSpeed=1,this.enableRotate=!0,this.rotateSpeed=1,this.enablePan=!0,this.panSpeed=1,this.screenSpacePanning=!0,this.keyPanSpeed=7,this.zoomToCursor=!1,this.autoRotate=!1,this.autoRotateSpeed=2,this.keys={LEFT:`ArrowLeft`,UP:`ArrowUp`,RIGHT:`ArrowRight`,BOTTOM:`ArrowDown`},this.mouseButtons={LEFT:O.ROTATE,MIDDLE:O.DOLLY,RIGHT:O.PAN},this.touches={ONE:T.ROTATE,TWO:T.DOLLY_PAN},this.target0=this.target.clone(),this.position0=this.object.position.clone(),this.zoom0=this.object.zoom,this._domElementKeyEvents=null,this.getPolarAngle=function(){return o.phi},this.getAzimuthalAngle=function(){return o.theta},this.getDistance=function(){return this.object.position.distanceTo(this.target)},this.listenToKeyEvents=function(e){e.addEventListener(`keydown`,le),this._domElementKeyEvents=e},this.stopListenToKeyEvents=function(){this._domElementKeyEvents.removeEventListener(`keydown`,le),this._domElementKeyEvents=null},this.saveState=function(){n.target0.copy(n.target),n.position0.copy(n.object.position),n.zoom0=n.object.zoom},this.reset=function(){n.target.copy(n.target0),n.object.position.copy(n.position0),n.object.zoom=n.zoom0,n.object.updateProjectionMatrix(),n.dispatchEvent(We),n.update(),i=r.NONE},this.update=function(){let t=new F,u=new re().setFromUnitVectors(e.up,new F(0,1,0)),d=u.clone().invert(),f=new F,p=new re,m=new F,h=2*Math.PI;return function(g=null){let _=n.object.position;t.copy(_).sub(n.target),t.applyQuaternion(u),o.setFromVector3(t),n.autoRotate&&i===r.NONE&&E(function(e){return e===null?2*Math.PI/60/60*n.autoRotateSpeed:2*Math.PI/60*n.autoRotateSpeed*e}(g)),n.enableDamping?(o.theta+=s.theta*n.dampingFactor,o.phi+=s.phi*n.dampingFactor):(o.theta+=s.theta,o.phi+=s.phi);let v=n.minAzimuthAngle,S=n.maxAzimuthAngle;isFinite(v)&&isFinite(S)&&(v<-Math.PI?v+=h:v>Math.PI&&(v-=h),S<-Math.PI?S+=h:S>Math.PI&&(S-=h),o.theta=v<=S?Math.max(v,Math.min(S,o.theta)):o.theta>(v+S)/2?Math.max(v,o.theta):Math.min(S,o.theta)),o.phi=Math.max(n.minPolarAngle,Math.min(n.maxPolarAngle,o.phi)),o.makeSafe(),!0===n.enableDamping?n.target.addScaledVector(l,n.dampingFactor):n.target.add(l),n.target.sub(n.cursor),n.target.clampLength(n.minTargetRadius,n.maxTargetRadius),n.target.add(n.cursor),n.zoomToCursor&&x||n.object.isOrthographicCamera?o.radius=N(o.radius):o.radius=N(o.radius*c),t.setFromSpherical(o),t.applyQuaternion(d),_.copy(n.target).add(t),n.object.lookAt(n.target),!0===n.enableDamping?(s.theta*=1-n.dampingFactor,s.phi*=1-n.dampingFactor,l.multiplyScalar(1-n.dampingFactor)):(s.set(0,0,0),l.set(0,0,0));let C=!1;if(n.zoomToCursor&&x){let r=null;if(n.object.isPerspectiveCamera){let e=t.length();r=N(e*c);let i=e-r;n.object.position.addScaledVector(y,i),n.object.updateMatrixWorld()}else if(n.object.isOrthographicCamera){let e=new F(b.x,b.y,0);e.unproject(n.object),n.object.zoom=Math.max(n.minZoom,Math.min(n.maxZoom,n.object.zoom/c)),n.object.updateProjectionMatrix(),C=!0;let i=new F(b.x,b.y,0);i.unproject(n.object),n.object.position.sub(i).add(e),n.object.updateMatrixWorld(),r=t.length()}else console.warn(`WARNING: OrbitControls.js encountered an unknown camera type - zoom to cursor disabled.`),n.zoomToCursor=!1;r!==null&&(this.screenSpacePanning?n.target.set(0,0,-1).transformDirection(n.object.matrix).multiplyScalar(r).add(n.object.position):(qe.origin.copy(n.object.position),qe.direction.set(0,0,-1).transformDirection(n.object.matrix),Math.abs(n.object.up.dot(qe.direction))<Ye?e.lookAt(n.target):(Je.setFromNormalAndCoplanarPoint(n.object.up,n.target),qe.intersectPlane(Je,n.target))))}else n.object.isOrthographicCamera&&(n.object.zoom=Math.max(n.minZoom,Math.min(n.maxZoom,n.object.zoom/c)),n.object.updateProjectionMatrix(),C=!0);return c=1,x=!1,!!(C||f.distanceToSquared(n.object.position)>a||8*(1-p.dot(n.object.quaternion))>a||m.distanceToSquared(n.target)>0)&&(n.dispatchEvent(We),f.copy(n.object.position),p.copy(n.object.quaternion),m.copy(n.target),!0)}}(),this.dispose=function(){n.domElement.removeEventListener(`contextmenu`,ue),n.domElement.removeEventListener(`pointerdown`,R),n.domElement.removeEventListener(`pointercancel`,B),n.domElement.removeEventListener(`wheel`,V),n.domElement.removeEventListener(`pointermove`,z),n.domElement.removeEventListener(`pointerup`,B),n._domElementKeyEvents!==null&&(n._domElementKeyEvents.removeEventListener(`keydown`,le),n._domElementKeyEvents=null)};let n=this,r={NONE:-1,ROTATE:0,DOLLY:1,PAN:2,TOUCH_ROTATE:3,TOUCH_PAN:4,TOUCH_DOLLY_PAN:5,TOUCH_DOLLY_ROTATE:6},i=r.NONE,a=1e-6,o=new be,s=new be,c=1,l=new F,u=new j,d=new j,f=new j,p=new j,m=new j,h=new j,g=new j,_=new j,v=new j,y=new F,b=new j,x=!1,S=[],C={};function w(){return .95**n.zoomSpeed}function E(e){s.theta-=e}function D(e){s.phi-=e}let k=function(){let e=new F;return function(t,n){e.setFromMatrixColumn(n,0),e.multiplyScalar(-t),l.add(e)}}(),A=function(){let e=new F;return function(t,r){!0===n.screenSpacePanning?e.setFromMatrixColumn(r,1):(e.setFromMatrixColumn(r,0),e.crossVectors(n.object.up,e)),e.multiplyScalar(t),l.add(e)}}(),M=function(){let e=new F;return function(t,r){let i=n.domElement;if(n.object.isPerspectiveCamera){let a=n.object.position;e.copy(a).sub(n.target);let o=e.length();o*=Math.tan(n.object.fov/2*Math.PI/180),k(2*t*o/i.clientHeight,n.object.matrix),A(2*r*o/i.clientHeight,n.object.matrix)}else n.object.isOrthographicCamera?(k(t*(n.object.right-n.object.left)/n.object.zoom/i.clientWidth,n.object.matrix),A(r*(n.object.top-n.object.bottom)/n.object.zoom/i.clientHeight,n.object.matrix)):(console.warn(`WARNING: OrbitControls.js encountered an unknown camera type - pan disabled.`),n.enablePan=!1)}}();function ee(e){n.object.isPerspectiveCamera||n.object.isOrthographicCamera?c/=e:(console.warn(`WARNING: OrbitControls.js encountered an unknown camera type - dolly/zoom disabled.`),n.enableZoom=!1)}function te(e){n.object.isPerspectiveCamera||n.object.isOrthographicCamera?c*=e:(console.warn(`WARNING: OrbitControls.js encountered an unknown camera type - dolly/zoom disabled.`),n.enableZoom=!1)}function ne(e){if(!n.zoomToCursor)return;x=!0;let t=n.domElement.getBoundingClientRect(),r=e.clientX-t.left,i=e.clientY-t.top,a=t.width,o=t.height;b.x=r/a*2-1,b.y=-i/o*2+1,y.set(b.x,b.y,1).unproject(n.object).sub(n.object.position).normalize()}function N(e){return Math.max(n.minDistance,Math.min(n.maxDistance,e))}function ie(e){u.set(e.clientX,e.clientY)}function ae(e){p.set(e.clientX,e.clientY)}function P(){if(S.length===1)u.set(S[0].pageX,S[0].pageY);else{let e=.5*(S[0].pageX+S[1].pageX),t=.5*(S[0].pageY+S[1].pageY);u.set(e,t)}}function oe(){if(S.length===1)p.set(S[0].pageX,S[0].pageY);else{let e=.5*(S[0].pageX+S[1].pageX),t=.5*(S[0].pageY+S[1].pageY);p.set(e,t)}}function I(){let e=S[0].pageX-S[1].pageX,t=S[0].pageY-S[1].pageY,n=Math.sqrt(e*e+t*t);g.set(0,n)}function se(e){if(S.length==1)d.set(e.pageX,e.pageY);else{let t=H(e),n=.5*(e.pageX+t.x),r=.5*(e.pageY+t.y);d.set(n,r)}f.subVectors(d,u).multiplyScalar(n.rotateSpeed);let t=n.domElement;E(2*Math.PI*f.x/t.clientHeight),D(2*Math.PI*f.y/t.clientHeight),u.copy(d)}function L(e){if(S.length===1)m.set(e.pageX,e.pageY);else{let t=H(e),n=.5*(e.pageX+t.x),r=.5*(e.pageY+t.y);m.set(n,r)}h.subVectors(m,p).multiplyScalar(n.panSpeed),M(h.x,h.y),p.copy(m)}function ce(e){let t=H(e),r=e.pageX-t.x,i=e.pageY-t.y,a=Math.sqrt(r*r+i*i);_.set(0,a),v.set(0,(_.y/g.y)**+n.zoomSpeed),ee(v.y),g.copy(_)}function R(e){!1!==n.enabled&&(S.length===0&&(n.domElement.setPointerCapture(e.pointerId),n.domElement.addEventListener(`pointermove`,z),n.domElement.addEventListener(`pointerup`,B)),function(e){S.push(e)}(e),e.pointerType===`touch`?function(e){switch(de(e),S.length){case 1:switch(n.touches.ONE){case T.ROTATE:if(!1===n.enableRotate)return;P(),i=r.TOUCH_ROTATE;break;case T.PAN:if(!1===n.enablePan)return;oe(),i=r.TOUCH_PAN;break;default:i=r.NONE}break;case 2:switch(n.touches.TWO){case T.DOLLY_PAN:if(!1===n.enableZoom&&!1===n.enablePan)return;n.enableZoom&&I(),n.enablePan&&oe(),i=r.TOUCH_DOLLY_PAN;break;case T.DOLLY_ROTATE:if(!1===n.enableZoom&&!1===n.enableRotate)return;n.enableZoom&&I(),n.enableRotate&&P(),i=r.TOUCH_DOLLY_ROTATE;break;default:i=r.NONE}break;default:i=r.NONE}i!==r.NONE&&n.dispatchEvent(Ge)}(e):function(e){let t;switch(e.button){case 0:t=n.mouseButtons.LEFT;break;case 1:t=n.mouseButtons.MIDDLE;break;case 2:t=n.mouseButtons.RIGHT;break;default:t=-1}switch(t){case O.DOLLY:if(!1===n.enableZoom)return;(function(e){ne(e),g.set(e.clientX,e.clientY)})(e),i=r.DOLLY;break;case O.ROTATE:if(e.ctrlKey||e.metaKey||e.shiftKey){if(!1===n.enablePan)return;ae(e),i=r.PAN}else{if(!1===n.enableRotate)return;ie(e),i=r.ROTATE}break;case O.PAN:if(e.ctrlKey||e.metaKey||e.shiftKey){if(!1===n.enableRotate)return;ie(e),i=r.ROTATE}else{if(!1===n.enablePan)return;ae(e),i=r.PAN}break;default:i=r.NONE}i!==r.NONE&&n.dispatchEvent(Ge)}(e))}function z(e){!1!==n.enabled&&(e.pointerType===`touch`?function(e){switch(de(e),i){case r.TOUCH_ROTATE:if(!1===n.enableRotate)return;se(e),n.update();break;case r.TOUCH_PAN:if(!1===n.enablePan)return;L(e),n.update();break;case r.TOUCH_DOLLY_PAN:if(!1===n.enableZoom&&!1===n.enablePan)return;(function(e){n.enableZoom&&ce(e),n.enablePan&&L(e)})(e),n.update();break;case r.TOUCH_DOLLY_ROTATE:if(!1===n.enableZoom&&!1===n.enableRotate)return;(function(e){n.enableZoom&&ce(e),n.enableRotate&&se(e)})(e),n.update();break;default:i=r.NONE}}(e):function(e){switch(i){case r.ROTATE:if(!1===n.enableRotate)return;(function(e){d.set(e.clientX,e.clientY),f.subVectors(d,u).multiplyScalar(n.rotateSpeed);let t=n.domElement;E(2*Math.PI*f.x/t.clientHeight),D(2*Math.PI*f.y/t.clientHeight),u.copy(d),n.update()})(e);break;case r.DOLLY:if(!1===n.enableZoom)return;(function(e){_.set(e.clientX,e.clientY),v.subVectors(_,g),v.y>0?ee(w()):v.y<0&&te(w()),g.copy(_),n.update()})(e);break;case r.PAN:if(!1===n.enablePan)return;(function(e){m.set(e.clientX,e.clientY),h.subVectors(m,p).multiplyScalar(n.panSpeed),M(h.x,h.y),p.copy(m),n.update()})(e)}}(e))}function B(e){(function(e){delete C[e.pointerId];for(let t=0;t<S.length;t++)if(S[t].pointerId==e.pointerId)return void S.splice(t,1)})(e),S.length===0&&(n.domElement.releasePointerCapture(e.pointerId),n.domElement.removeEventListener(`pointermove`,z),n.domElement.removeEventListener(`pointerup`,B)),n.dispatchEvent(Ke),i=r.NONE}function V(e){!1!==n.enabled&&!1!==n.enableZoom&&i===r.NONE&&(e.preventDefault(),n.dispatchEvent(Ge),function(e){ne(e),e.deltaY<0?te(w()):e.deltaY>0&&ee(w()),n.update()}(e),n.dispatchEvent(Ke))}function le(e){!1!==n.enabled&&!1!==n.enablePan&&function(e){let t=!1;switch(e.code){case n.keys.UP:e.ctrlKey||e.metaKey||e.shiftKey?D(2*Math.PI*n.rotateSpeed/n.domElement.clientHeight):M(0,n.keyPanSpeed),t=!0;break;case n.keys.BOTTOM:e.ctrlKey||e.metaKey||e.shiftKey?D(-2*Math.PI*n.rotateSpeed/n.domElement.clientHeight):M(0,-n.keyPanSpeed),t=!0;break;case n.keys.LEFT:e.ctrlKey||e.metaKey||e.shiftKey?E(2*Math.PI*n.rotateSpeed/n.domElement.clientHeight):M(n.keyPanSpeed,0),t=!0;break;case n.keys.RIGHT:e.ctrlKey||e.metaKey||e.shiftKey?E(-2*Math.PI*n.rotateSpeed/n.domElement.clientHeight):M(-n.keyPanSpeed,0),t=!0}t&&(e.preventDefault(),n.update())}(e)}function ue(e){!1!==n.enabled&&e.preventDefault()}function de(e){let t=C[e.pointerId];t===void 0&&(t=new j,C[e.pointerId]=t),t.set(e.pageX,e.pageY)}function H(e){let t=e.pointerId===S[0].pointerId?S[1]:S[0];return C[t.pointerId]}n.domElement.addEventListener(`contextmenu`,ue),n.domElement.addEventListener(`pointerdown`,R),n.domElement.addEventListener(`pointercancel`,B),n.domElement.addEventListener(`wheel`,V,{passive:!1}),this.update()}};U.line={worldUnits:{value:1},linewidth:{value:1},resolution:{value:new j(1,1)},dashOffset:{value:0},dashScale:{value:1},dashSize:{value:1},gapSize:{value:1}},L.line={uniforms:oe.merge([U.common,U.fog,U.line]),vertexShader:`
		#include <common>
		#include <color_pars_vertex>
		#include <fog_pars_vertex>
		#include <logdepthbuf_pars_vertex>
		#include <clipping_planes_pars_vertex>

		uniform float linewidth;
		uniform vec2 resolution;

		attribute vec3 instanceStart;
		attribute vec3 instanceEnd;

		attribute vec3 instanceColorStart;
		attribute vec3 instanceColorEnd;

		#ifdef WORLD_UNITS

			varying vec4 worldPos;
			varying vec3 worldStart;
			varying vec3 worldEnd;

			#ifdef USE_DASH

				varying vec2 vUv;

			#endif

		#else

			varying vec2 vUv;

		#endif

		#ifdef USE_DASH

			uniform float dashScale;
			attribute float instanceDistanceStart;
			attribute float instanceDistanceEnd;
			varying float vLineDistance;

		#endif

		void trimSegment( const in vec4 start, inout vec4 end ) {

			// trim end segment so it terminates between the camera plane and the near plane

			// conservative estimate of the near plane
			float a = projectionMatrix[ 2 ][ 2 ]; // 3nd entry in 3th column
			float b = projectionMatrix[ 3 ][ 2 ]; // 3nd entry in 4th column
			float nearEstimate = - 0.5 * b / a;

			float alpha = ( nearEstimate - start.z ) / ( end.z - start.z );

			end.xyz = mix( start.xyz, end.xyz, alpha );

		}

		void main() {

			#ifdef USE_COLOR

				vColor.xyz = ( position.y < 0.5 ) ? instanceColorStart : instanceColorEnd;

			#endif

			#ifdef USE_DASH

				vLineDistance = ( position.y < 0.5 ) ? dashScale * instanceDistanceStart : dashScale * instanceDistanceEnd;
				vUv = uv;

			#endif

			float aspect = resolution.x / resolution.y;

			// camera space
			vec4 start = modelViewMatrix * vec4( instanceStart, 1.0 );
			vec4 end = modelViewMatrix * vec4( instanceEnd, 1.0 );

			#ifdef WORLD_UNITS

				worldStart = start.xyz;
				worldEnd = end.xyz;

			#else

				vUv = uv;

			#endif

			// special case for perspective projection, and segments that terminate either in, or behind, the camera plane
			// clearly the gpu firmware has a way of addressing this issue when projecting into ndc space
			// but we need to perform ndc-space calculations in the shader, so we must address this issue directly
			// perhaps there is a more elegant solution -- WestLangley

			bool perspective = ( projectionMatrix[ 2 ][ 3 ] == - 1.0 ); // 4th entry in the 3rd column

			if ( perspective ) {

				if ( start.z < 0.0 && end.z >= 0.0 ) {

					trimSegment( start, end );

				} else if ( end.z < 0.0 && start.z >= 0.0 ) {

					trimSegment( end, start );

				}

			}

			// clip space
			vec4 clipStart = projectionMatrix * start;
			vec4 clipEnd = projectionMatrix * end;

			// ndc space
			vec3 ndcStart = clipStart.xyz / clipStart.w;
			vec3 ndcEnd = clipEnd.xyz / clipEnd.w;

			// direction
			vec2 dir = ndcEnd.xy - ndcStart.xy;

			// account for clip-space aspect ratio
			dir.x *= aspect;
			dir = normalize( dir );

			#ifdef WORLD_UNITS

				// get the offset direction as perpendicular to the view vector
				vec3 worldDir = normalize( end.xyz - start.xyz );
				vec3 offset;
				if ( position.y < 0.5 ) {

					offset = normalize( cross( start.xyz, worldDir ) );

				} else {

					offset = normalize( cross( end.xyz, worldDir ) );

				}

				// sign flip
				if ( position.x < 0.0 ) offset *= - 1.0;

				float forwardOffset = dot( worldDir, vec3( 0.0, 0.0, 1.0 ) );

				// don't extend the line if we're rendering dashes because we
				// won't be rendering the endcaps
				#ifndef USE_DASH

					// extend the line bounds to encompass  endcaps
					start.xyz += - worldDir * linewidth * 0.5;
					end.xyz += worldDir * linewidth * 0.5;

					// shift the position of the quad so it hugs the forward edge of the line
					offset.xy -= dir * forwardOffset;
					offset.z += 0.5;

				#endif

				// endcaps
				if ( position.y > 1.0 || position.y < 0.0 ) {

					offset.xy += dir * 2.0 * forwardOffset;

				}

				// adjust for linewidth
				offset *= linewidth * 0.5;

				// set the world position
				worldPos = ( position.y < 0.5 ) ? start : end;
				worldPos.xyz += offset;

				// project the worldpos
				vec4 clip = projectionMatrix * worldPos;

				// shift the depth of the projected points so the line
				// segments overlap neatly
				vec3 clipPose = ( position.y < 0.5 ) ? ndcStart : ndcEnd;
				clip.z = clipPose.z * clip.w;

			#else

				vec2 offset = vec2( dir.y, - dir.x );
				// undo aspect ratio adjustment
				dir.x /= aspect;
				offset.x /= aspect;

				// sign flip
				if ( position.x < 0.0 ) offset *= - 1.0;

				// endcaps
				if ( position.y < 0.0 ) {

					offset += - dir;

				} else if ( position.y > 1.0 ) {

					offset += dir;

				}

				// adjust for linewidth
				offset *= linewidth;

				// adjust for clip-space to screen-space conversion // maybe resolution should be based on viewport ...
				offset /= resolution.y;

				// select end
				vec4 clip = ( position.y < 0.5 ) ? clipStart : clipEnd;

				// back to clip space
				offset *= clip.w;

				clip.xy += offset;

			#endif

			gl_Position = clip;

			vec4 mvPosition = ( position.y < 0.5 ) ? start : end; // this is an approximation

			#include <logdepthbuf_vertex>
			#include <clipping_planes_vertex>
			#include <fog_vertex>

		}
		`,fragmentShader:`
		uniform vec3 diffuse;
		uniform float opacity;
		uniform float linewidth;

		#ifdef USE_DASH

			uniform float dashOffset;
			uniform float dashSize;
			uniform float gapSize;

		#endif

		varying float vLineDistance;

		#ifdef WORLD_UNITS

			varying vec4 worldPos;
			varying vec3 worldStart;
			varying vec3 worldEnd;

			#ifdef USE_DASH

				varying vec2 vUv;

			#endif

		#else

			varying vec2 vUv;

		#endif

		#include <common>
		#include <color_pars_fragment>
		#include <fog_pars_fragment>
		#include <logdepthbuf_pars_fragment>
		#include <clipping_planes_pars_fragment>

		vec2 closestLineToLine(vec3 p1, vec3 p2, vec3 p3, vec3 p4) {

			float mua;
			float mub;

			vec3 p13 = p1 - p3;
			vec3 p43 = p4 - p3;

			vec3 p21 = p2 - p1;

			float d1343 = dot( p13, p43 );
			float d4321 = dot( p43, p21 );
			float d1321 = dot( p13, p21 );
			float d4343 = dot( p43, p43 );
			float d2121 = dot( p21, p21 );

			float denom = d2121 * d4343 - d4321 * d4321;

			float numer = d1343 * d4321 - d1321 * d4343;

			mua = numer / denom;
			mua = clamp( mua, 0.0, 1.0 );
			mub = ( d1343 + d4321 * ( mua ) ) / d4343;
			mub = clamp( mub, 0.0, 1.0 );

			return vec2( mua, mub );

		}

		void main() {

			#include <clipping_planes_fragment>

			#ifdef USE_DASH

				if ( vUv.y < - 1.0 || vUv.y > 1.0 ) discard; // discard endcaps

				if ( mod( vLineDistance + dashOffset, dashSize + gapSize ) > dashSize ) discard; // todo - FIX

			#endif

			float alpha = opacity;

			#ifdef WORLD_UNITS

				// Find the closest points on the view ray and the line segment
				vec3 rayEnd = normalize( worldPos.xyz ) * 1e5;
				vec3 lineDir = worldEnd - worldStart;
				vec2 params = closestLineToLine( worldStart, worldEnd, vec3( 0.0, 0.0, 0.0 ), rayEnd );

				vec3 p1 = worldStart + lineDir * params.x;
				vec3 p2 = rayEnd * params.y;
				vec3 delta = p1 - p2;
				float len = length( delta );
				float norm = len / linewidth;

				#ifndef USE_DASH

					#ifdef USE_ALPHA_TO_COVERAGE

						float dnorm = fwidth( norm );
						alpha = 1.0 - smoothstep( 0.5 - dnorm, 0.5 + dnorm, norm );

					#else

						if ( norm > 0.5 ) {

							discard;

						}

					#endif

				#endif

			#else

				#ifdef USE_ALPHA_TO_COVERAGE

					// artifacts appear on some hardware if a derivative is taken within a conditional
					float a = vUv.x;
					float b = ( vUv.y > 0.0 ) ? vUv.y - 1.0 : vUv.y + 1.0;
					float len2 = a * a + b * b;
					float dlen = fwidth( len2 );

					if ( abs( vUv.y ) > 1.0 ) {

						alpha = 1.0 - smoothstep( 1.0 - dlen, 1.0 + dlen, len2 );

					}

				#else

					if ( abs( vUv.y ) > 1.0 ) {

						float a = vUv.x;
						float b = ( vUv.y > 0.0 ) ? vUv.y - 1.0 : vUv.y + 1.0;
						float len2 = a * a + b * b;

						if ( len2 > 1.0 ) discard;

					}

				#endif

			#endif

			vec4 diffuseColor = vec4( diffuse, alpha );

			#include <logdepthbuf_fragment>
			#include <color_fragment>

			gl_FragColor = vec4( diffuseColor.rgb, alpha );

			#include <tonemapping_fragment>
			#include <colorspace_fragment>
			#include <fog_fragment>
			#include <premultiplied_alpha_fragment>

		}
		`};var Ze=class extends ee{constructor(e){super({type:`LineMaterial`,uniforms:oe.clone(L.line.uniforms),vertexShader:L.line.vertexShader,fragmentShader:L.line.fragmentShader,clipping:!0}),this.isLineMaterial=!0,this.setValues(e)}get color(){return this.uniforms.diffuse.value}set color(e){this.uniforms.diffuse.value=e}get worldUnits(){return`WORLD_UNITS`in this.defines}set worldUnits(e){!0===e?this.defines.WORLD_UNITS=``:delete this.defines.WORLD_UNITS}get linewidth(){return this.uniforms.linewidth.value}set linewidth(e){this.uniforms.linewidth&&(this.uniforms.linewidth.value=e)}get dashed(){return`USE_DASH`in this.defines}set dashed(e){!0===e!==this.dashed&&(this.needsUpdate=!0),!0===e?this.defines.USE_DASH=``:delete this.defines.USE_DASH}get dashScale(){return this.uniforms.dashScale.value}set dashScale(e){this.uniforms.dashScale.value=e}get dashSize(){return this.uniforms.dashSize.value}set dashSize(e){this.uniforms.dashSize.value=e}get dashOffset(){return this.uniforms.dashOffset.value}set dashOffset(e){this.uniforms.dashOffset.value=e}get gapSize(){return this.uniforms.gapSize.value}set gapSize(e){this.uniforms.gapSize.value=e}get opacity(){return this.uniforms.opacity.value}set opacity(e){this.uniforms&&(this.uniforms.opacity.value=e)}get resolution(){return this.uniforms.resolution.value}set resolution(e){this.uniforms.resolution.value.copy(e)}get alphaToCoverage(){return`USE_ALPHA_TO_COVERAGE`in this.defines}set alphaToCoverage(e){this.defines&&(!0===e!==this.alphaToCoverage&&(this.needsUpdate=!0),!0===e?(this.defines.USE_ALPHA_TO_COVERAGE=``,this.extensions.derivatives=!0):(delete this.defines.USE_ALPHA_TO_COVERAGE,this.extensions.derivatives=!1))}},Qe=new z,$e=new F,et=class extends ye{constructor(){super(),this.isLineSegmentsGeometry=!0,this.type=`LineSegmentsGeometry`,this.setIndex([0,2,1,2,3,1,2,4,3,4,5,3,4,6,5,6,7,5]),this.setAttribute(`position`,new V([-1,2,0,1,2,0,-1,1,0,1,1,0,-1,0,0,1,0,0,-1,-1,0,1,-1,0],3)),this.setAttribute(`uv`,new V([-1,2,1,2,-1,1,1,1,-1,-1,1,-1,-1,-2,1,-2],2))}applyMatrix4(e){let t=this.attributes.instanceStart,n=this.attributes.instanceEnd;return t!==void 0&&(t.applyMatrix4(e),n.applyMatrix4(e),t.needsUpdate=!0),this.boundingBox!==null&&this.computeBoundingBox(),this.boundingSphere!==null&&this.computeBoundingSphere(),this}setPositions(e){let t;e instanceof Float32Array?t=e:Array.isArray(e)&&(t=new Float32Array(e));let n=new ce(t,6,1);return this.setAttribute(`instanceStart`,new ve(n,3,0)),this.setAttribute(`instanceEnd`,new ve(n,3,3)),this.computeBoundingBox(),this.computeBoundingSphere(),this}setColors(e){let t;e instanceof Float32Array?t=e:Array.isArray(e)&&(t=new Float32Array(e));let n=new ce(t,6,1);return this.setAttribute(`instanceColorStart`,new ve(n,3,0)),this.setAttribute(`instanceColorEnd`,new ve(n,3,3)),this}fromWireframeGeometry(e){return this.setPositions(e.attributes.position.array),this}fromEdgesGeometry(e){return this.setPositions(e.attributes.position.array),this}fromMesh(e){return this.fromWireframeGeometry(new A(e.geometry)),this}fromLineSegments(e){let t=e.geometry;return this.setPositions(t.attributes.position.array),this}computeBoundingBox(){this.boundingBox===null&&(this.boundingBox=new z);let e=this.attributes.instanceStart,t=this.attributes.instanceEnd;e!==void 0&&t!==void 0&&(this.boundingBox.setFromBufferAttribute(e),Qe.setFromBufferAttribute(t),this.boundingBox.union(Qe))}computeBoundingSphere(){this.boundingSphere===null&&(this.boundingSphere=new ie),this.boundingBox===null&&this.computeBoundingBox();let e=this.attributes.instanceStart,t=this.attributes.instanceEnd;if(e!==void 0&&t!==void 0){let n=this.boundingSphere.center;this.boundingBox.getCenter(n);let r=0;for(let i=0,a=e.count;i<a;i++)$e.fromBufferAttribute(e,i),r=Math.max(r,n.distanceToSquared($e)),$e.fromBufferAttribute(t,i),r=Math.max(r,n.distanceToSquared($e));this.boundingSphere.radius=Math.sqrt(r),isNaN(this.boundingSphere.radius)&&console.error(`THREE.LineSegmentsGeometry.computeBoundingSphere(): Computed radius is NaN. The instanced position data is likely to have NaN values.`,this)}}toJSON(){}applyMatrix(e){return console.warn(`THREE.LineSegmentsGeometry: applyMatrix() has been renamed to applyMatrix4().`),this.applyMatrix4(e)}},tt=new F,nt=new F,q=new I,J=new I,Y=new I,rt=new F,it=new N,X=new ae,at=new F,ot=new z,st=new ie,Z=new I,Q,ct;function lt(e,t,n){return Z.set(0,0,-t,1).applyMatrix4(e.projectionMatrix),Z.multiplyScalar(1/Z.w),Z.x=ct/n.width,Z.y=ct/n.height,Z.applyMatrix4(e.projectionMatrixInverse),Z.multiplyScalar(1/Z.w),Math.abs(Math.max(Z.x,Z.y))}var ut=class extends H{constructor(e=new et,t=new Ze({color:16777215*Math.random()})){super(e,t),this.isLineSegments2=!0,this.type=`LineSegments2`}computeLineDistances(){let e=this.geometry,t=e.attributes.instanceStart,n=e.attributes.instanceEnd,r=new Float32Array(2*t.count);for(let e=0,i=0,a=t.count;e<a;e++,i+=2)tt.fromBufferAttribute(t,e),nt.fromBufferAttribute(n,e),r[i]=i===0?0:r[i-1],r[i+1]=r[i]+tt.distanceTo(nt);let i=new ce(r,2,1);return e.setAttribute(`instanceDistanceStart`,new ve(i,1,0)),e.setAttribute(`instanceDistanceEnd`,new ve(i,1,1)),this}raycast(e,t){let n=this.material.worldUnits,r=e.camera;r!==null||n||console.error(`LineSegments2: "Raycaster.camera" needs to be set in order to raycast against LineSegments2 while worldUnits is set to false.`);let i=e.params.Line2!==void 0&&e.params.Line2.threshold||0;Q=e.ray;let a=this.matrixWorld,o=this.geometry,s=this.material,c,l;ct=s.linewidth+i,o.boundingSphere===null&&o.computeBoundingSphere(),st.copy(o.boundingSphere).applyMatrix4(a),c=n?.5*ct:lt(r,Math.max(r.near,st.distanceToPoint(Q.origin)),s.resolution),st.radius+=c,!1!==Q.intersectsSphere(st)&&(o.boundingBox===null&&o.computeBoundingBox(),ot.copy(o.boundingBox).applyMatrix4(a),l=n?.5*ct:lt(r,Math.max(r.near,ot.distanceToPoint(Q.origin)),s.resolution),ot.expandByScalar(l),!1!==Q.intersectsBox(ot)&&(n?function(e,t){let n=e.matrixWorld,r=e.geometry,i=r.attributes.instanceStart,a=r.attributes.instanceEnd;for(let o=0,s=Math.min(r.instanceCount,i.count);o<s;o++){X.start.fromBufferAttribute(i,o),X.end.fromBufferAttribute(a,o),X.applyMatrix4(n);let r=new F,s=new F;Q.distanceSqToSegment(X.start,X.end,s,r),s.distanceTo(r)<.5*ct&&t.push({point:s,pointOnLine:r,distance:Q.origin.distanceTo(s),object:e,face:null,faceIndex:o,uv:null,uv1:null})}}(this,t):function(e,t,n){let r=t.projectionMatrix,i=e.material.resolution,a=e.matrixWorld,o=e.geometry,s=o.attributes.instanceStart,c=o.attributes.instanceEnd,l=Math.min(o.instanceCount,s.count),u=-t.near;Q.at(1,Y),Y.w=1,Y.applyMatrix4(t.matrixWorldInverse),Y.applyMatrix4(r),Y.multiplyScalar(1/Y.w),Y.x*=i.x/2,Y.y*=i.y/2,Y.z=0,rt.copy(Y),it.multiplyMatrices(t.matrixWorldInverse,a);for(let t=0,o=l;t<o;t++){if(q.fromBufferAttribute(s,t),J.fromBufferAttribute(c,t),q.w=1,J.w=1,q.applyMatrix4(it),J.applyMatrix4(it),q.z>u&&J.z>u)continue;if(q.z>u){let e=q.z-J.z,t=(q.z-u)/e;q.lerp(J,t)}else if(J.z>u){let e=J.z-q.z,t=(J.z-u)/e;J.lerp(q,t)}q.applyMatrix4(r),J.applyMatrix4(r),q.multiplyScalar(1/q.w),J.multiplyScalar(1/J.w),q.x*=i.x/2,q.y*=i.y/2,J.x*=i.x/2,J.y*=i.y/2,X.start.copy(q),X.start.z=0,X.end.copy(J),X.end.z=0;let o=X.closestPointToPointParameter(rt,!0);X.at(o,at);let l=D.lerp(q.z,J.z,o),d=l>=-1&&l<=1,f=rt.distanceTo(at)<.5*ct;if(d&&f){X.start.fromBufferAttribute(s,t),X.end.fromBufferAttribute(c,t),X.start.applyMatrix4(a),X.end.applyMatrix4(a);let r=new F,i=new F;Q.distanceSqToSegment(X.start,X.end,i,r),n.push({point:i,pointOnLine:r,distance:Q.origin.distanceTo(i),object:e,face:null,faceIndex:t,uv:null,uv1:null})}}}(this,r,t)))}},dt=class extends P{constructor(e,t,n,r,i=4473924,a=8947848){i=new W(i),a=new W(a);let o=Math.round(e/t);n=Math.round(n/r)*r/2;let s=[],c=[],l=0;for(let r=-1*(e=o*t/2);r<=e;r+=t){s.push(r,0,-1*n,r,0,n);let e=r===0?i:a;e.toArray(c,l),l+=3,e.toArray(c,l),l+=3,e.toArray(c,l),l+=3,e.toArray(c,l),l+=3}for(let t=-1*n;t<=n;t+=r){s.push(-1*e,0,t,e,0,t);let n=t===0?i:a;n.toArray(c,l),l+=3,n.toArray(c,l),l+=3,n.toArray(c,l),l+=3,n.toArray(c,l),l+=3}let u=new B;u.setAttribute(`position`,new V(s,3)),u.setAttribute(`color`,new V(c,3)),super(u,new E({vertexColors:!0,toneMapped:!1}))}};function ft(e,t,n,r){let i=function(e,t,n){e*=.5,t*=.5,n*=.5;let r=new B,i=[];return i.push(-e,-t,-n,-e,t,-n,-e,t,-n,e,t,-n,e,t,-n,e,-t,-n,e,-t,-n,-e,-t,-n,-e,-t,n,-e,t,n,-e,t,n,e,t,n,e,t,n,e,-t,n,e,-t,n,-e,-t,n,-e,-t,-n,-e,-t,n,-e,t,-n,-e,t,n,e,t,-n,e,t,n,e,-t,-n,e,-t,n),r.setAttribute(`position`,new V(i,3)),r}(e,t,n),a=new P(i,new _e({color:new W(r),dashSize:3,gapSize:1}));return a.computeLineDistances(),a}var pt=function(){var e=0,t=document.createElement(`div`);function n(e){return t.appendChild(e.dom),e}function r(n){for(var r=0;r<t.children.length;r++)t.children[r].style.display=r===n?`block`:`none`;e=n}t.style.cssText=`position:fixed;top:0;left:0;cursor:pointer;opacity:0.9;z-index:10000`,t.addEventListener(`click`,(function(n){n.preventDefault(),r(++e%t.children.length)}),!1);var i=(performance||Date).now(),a=i,o=0,s=n(new pt.Panel(`FPS`,`#0ff`,`#002`)),c=n(new pt.Panel(`MS`,`#0f0`,`#020`));if(self.performance&&self.performance.memory)var l=n(new pt.Panel(`MB`,`#f08`,`#201`));return r(0),{REVISION:16,dom:t,addPanel:n,showPanel:r,begin:function(){i=(performance||Date).now()},end:function(){o++;var e=(performance||Date).now();if(c.update(e-i,200),e>=a+1e3&&(s.update(1e3*o/(e-a),100),a=e,o=0,l)){var t=performance.memory;l.update(t.usedJSHeapSize/1048576,t.jsHeapSizeLimit/1048576)}return e},update:function(){i=this.end()},domElement:t,setMode:r}};pt.Panel=function(e,t,n){var r=1/0,i=0,a=Math.round,o=a(window.devicePixelRatio||1),s=80*o,c=48*o,l=3*o,u=2*o,d=3*o,f=15*o,p=74*o,m=30*o,h=document.createElement(`canvas`);h.width=s,h.height=c,h.style.cssText=`width:80px;height:48px`;var g=h.getContext(`2d`);return g.font=`bold `+9*o+`px Helvetica,Arial,sans-serif`,g.textBaseline=`top`,g.fillStyle=n,g.fillRect(0,0,s,c),g.fillStyle=t,g.fillText(e,l,u),g.fillRect(d,f,p,m),g.fillStyle=n,g.globalAlpha=.9,g.fillRect(d,f,p,m),{dom:h,update:function(c,_){r=Math.min(r,c),i=Math.max(i,c),g.fillStyle=n,g.globalAlpha=1,g.fillRect(0,0,s,f),g.fillStyle=t,g.fillText(a(c)+` `+e+` (`+a(r)+`-`+a(i)+`)`,l,u),g.drawImage(h,d+o,f,p-o,m,d,f,p-o,m),g.fillRect(d+p-o,f,o,m),g.fillStyle=n,g.globalAlpha=.9,g.fillRect(d+p-o,f,o,a((1-c/_)*m))}}};var mt=pt,ht=class{constructor(e,t){this.openFolders=[],this.watchedObject=e,this.options=t,this.gui=new Le,this.gui.title(`Dev info`),this.setup()}setup(){this.loadOpenFolders(),this.options&&!this.options.renderer||this.setupRedererFolder(),this.options&&!this.options.camera||this.setupCameraFolder(),this.options&&!this.options.parser||this.setupParserFolder(),this.options&&!this.options.buildVolume||this.setupBuildVolumeFolder(),this.options&&!this.options.devHelpers||this.setupDevHelpers()}reset(){this.gui.destroy(),this.gui=new Le,this.gui.title(`Dev info`),this.setup()}loadOpenFolders(){this.openFolders=JSON.parse(localStorage.getItem(`dev-gui-open`)||`{}`).open||[]}saveOpenFolders(){this.openFolders=this.gui.foldersRecursive().filter((e=>!e._closed)).map((e=>e._title)),console.log(this.openFolders),localStorage.setItem(`dev-gui-open`,JSON.stringify({open:this.openFolders}))}setupRedererFolder(){let e=this.gui.addFolder(`Render Info`);this.openFolders.includes(`Render Info`)||e.close(),e.onOpenClose((()=>{this.saveOpenFolders()})),e.add(this.watchedObject.renderer.info.render,`triangles`).listen(),e.add(this.watchedObject.renderer.info.render,`calls`).listen(),e.add(this.watchedObject.renderer.info.render,`lines`).listen(),e.add(this.watchedObject.renderer.info.render,`points`).listen(),e.add(this.watchedObject.renderer.info.memory,`geometries`).listen(),e.add(this.watchedObject.renderer.info.memory,`textures`).listen(),e.add(this.watchedObject,`_lastRenderTime`).listen()}setupCameraFolder(){let e=this.gui.addFolder(`Camera`);this.openFolders.includes(`Camera`)||e.close(),e.onOpenClose((()=>{this.saveOpenFolders()}));let t=e.addFolder(`Camera position`);t.add(this.watchedObject.camera.position,`x`).listen(),t.add(this.watchedObject.camera.position,`y`).listen(),t.add(this.watchedObject.camera.position,`z`).listen();let n=e.addFolder(`Camera rotation`);n.add(this.watchedObject.camera.rotation,`x`).listen(),n.add(this.watchedObject.camera.rotation,`y`).listen(),n.add(this.watchedObject.camera.rotation,`z`).listen()}setupParserFolder(){let e=this.gui.addFolder(`Parser`);this.openFolders.includes(`Parser`)||e.close(),e.onOpenClose((()=>{this.saveOpenFolders()})),e.add(this.watchedObject.parser,`curZ`).listen(),e.add(this.watchedObject.parser,`maxZ`).listen(),e.add(this.watchedObject.parser,`tolerance`).listen(),e.add(this.watchedObject.parser.layers,`length`).name(`layers.count`).listen(),e.add(this.watchedObject.parser.lines,`length`).name(`lines.count`).listen()}setupBuildVolumeFolder(){let e=this.gui.addFolder(`Build Volume`);this.openFolders.includes(`Build Volume`)||e.close(),e.onOpenClose((()=>{this.saveOpenFolders()})),e.add(this.watchedObject.buildVolume,`x`).min(0).max(600).listen().onChange((()=>{this.watchedObject.render()})),e.add(this.watchedObject.buildVolume,`y`).min(0).max(600).listen().onChange((()=>{this.watchedObject.render()})),e.add(this.watchedObject.buildVolume,`z`).min(0).max(600).listen().onChange((()=>{this.watchedObject.render()}))}setupDevHelpers(){let e=this.gui.addFolder(`Dev Helpers`);this.openFolders.includes(`Dev Helpers`)||e.close(),e.onOpenClose((()=>{this.saveOpenFolders()})),e.add(this.watchedObject,`_wireframe`).listen().onChange((()=>{this.watchedObject.render()})),e.add(this.watchedObject,`render`).listen(),e.add(this.watchedObject,`clear`).listen()}},gt=class extends B{constructor(e=[new F],t=.6,n=.2,r=8){super(),this.type=`ExtrusionGeometry`,this.parameters={points:e,lineWidth:t,lineHeight:n,radialSegments:r,closed:!1};let i=new F,a=new F,o=new j,s=[],c=[],l=[],u=[];function d(o){let[l,u,d]=function(t){let n=e[t],r=new F,i=new F,a=new F,o=new F;r.copy(n).sub(e[t-1]||n).normalize().add((e[t+1]||n).clone().sub(n).normalize()).normalize();let s=Number.MAX_VALUE,c=Math.abs(r.x),l=Math.abs(r.y),u=Math.abs(r.z);return c<=s&&(s=c,i.set(1,0,0)),l<=s&&(s=l,i.set(0,1,0)),u<=s&&i.set(0,0,1),o.crossVectors(r,i).normalize(),i.crossVectors(r,o),a.crossVectors(r,i),[n,i,a]}(o);for(let e=0;e<=r;e++){let o=e/r*Math.PI*2,f=Math.sin(o),p=-Math.cos(o);a.x=p*u.x+f*d.x,a.y=p*u.y+f*d.y,a.z=p*u.z+f*d.z,a.normalize(),c.push(a.x,a.y,a.z),i.x=l.x+t*a.x*.5,i.y=l.y+t*a.y*.5,i.z=l.z+n*a.z*.5,s.push(i.x,i.y,i.z)}}(function(){for(let t=0;t<e.length;t++)d(t);d(!1===closed?e.length-1:0),function(){for(let t=0;t<e.length;t++)for(let n=0;n<=r;n++)o.x=t/e.length,o.y=n/r,l.push(o.x,o.y)}(),function(){for(let t=1;t<e.length;t++)for(let e=1;e<=r;e++){let n=(r+1)*(t-1)+(e-1),i=(r+1)*t+(e-1),a=(r+1)*t+e,o=(r+1)*(t-1)+e;u.push(n,i,o),u.push(i,a,o)}}()})(),this.setIndex(u),this.setAttribute(`position`,new V(s,3)),this.setAttribute(`normal`,new V(c,3)),this.setAttribute(`uv`,new V(l,2))}},_t=class e{static get initial(){let t=new e;return Object.assign(t,{x:0,y:0,z:0,r:0,e:0,i:0,j:0,t:0}),t}},vt={h:0,s:0,l:0},yt=class e{constructor(t){if(this.minLayerThreshold=.05,this.renderExtrusion=!0,this.renderTravel=!1,this.renderTubes=!1,this.extrusionWidth=.6,this.singleLayerMode=!1,this.initialCameraPosition=[-100,400,450],this.debug=!1,this.inches=!1,this.nonTravelmoves=[],this.disableGradient=!1,this.state=_t.initial,this.beyondFirstMove=!1,this.disposables=[],this._extrusionColor=e.defaultExtrusionColor,this.renderLayerIndex=0,this._geometries={},this._backgroundColor=new W(14737632),this._travelColor=new W(10027008),this._toolColors={},this.devMode=!1,this._lastRenderTime=0,this._wireframe=!1,this.minLayerThreshold=t.minLayerThreshold??this.minLayerThreshold,this.parser=new Ue(this.minLayerThreshold),this.scene=new M,this.scene.background=this._backgroundColor,t.backgroundColor!==void 0&&(this.backgroundColor=new W(t.backgroundColor)),this.targetId=t.targetId,this.endLayer=t.endLayer,this.startLayer=t.startLayer,this.lineWidth=t.lineWidth,this.lineHeight=t.lineHeight,this.buildVolume=t.buildVolume,this.initialCameraPosition=t.initialCameraPosition??this.initialCameraPosition,this.debug=t.debug??this.debug,this.renderExtrusion=t.renderExtrusion??this.renderExtrusion,this.renderTravel=t.renderTravel??this.renderTravel,this.nonTravelmoves=t.nonTravelMoves??this.nonTravelmoves,this.renderTubes=t.renderTubes??this.renderTubes,this.extrusionWidth=t.extrusionWidth??this.extrusionWidth,this.devMode=t.devMode??this.devMode,this.stats=this.devMode?new mt:void 0,t.extrusionColor!==void 0&&(this.extrusionColor=t.extrusionColor),t.travelColor!==void 0&&(this.travelColor=new W(t.travelColor)),t.topLayerColor!==void 0&&(this.topLayerColor=new W(t.topLayerColor)),t.lastSegmentColor!==void 0&&(this.lastSegmentColor=new W(t.lastSegmentColor)),t.toolColors){this._toolColors={};for(let[e,n]of Object.entries(t.toolColors))this._toolColors[parseInt(e)]=new W(n)}if(t.disableGradient!==void 0&&(this.disableGradient=t.disableGradient),console.info(`Using THREE r181`),console.debug(`opts`,t),this.targetId&&console.warn("`targetId` is deprecated and will removed in the future. Use `canvas` instead."),t.canvas)this.canvas=t.canvas,this.renderer=new me({canvas:this.canvas,preserveDrawingBuffer:!0});else{if(!this.targetId)throw Error(`Set either opts.canvas or opts.targetId`);let e=document.getElementById(this.targetId);if(!e)throw Error(`Unable to find element `+this.targetId);this.renderer=new me({preserveDrawingBuffer:!0}),this.canvas=this.renderer.domElement,e.appendChild(this.canvas)}this.camera=new de(25,this.canvas.offsetWidth/this.canvas.offsetHeight,10,5e3),this.camera.position.fromArray(this.initialCameraPosition);let n=this.camera.far,r=.8*n;this.scene.fog=new se(this._backgroundColor,r,n),this.resize(),this.controls=new Xe(this.camera,this.renderer.domElement),this.initScene(),this.animate(),t.allowDragNDrop&&this._enableDropHandler(),this.initStats()}get extrusionColor(){return this._extrusionColor}set extrusionColor(e){if(Array.isArray(e)){this._extrusionColor=[];for(let[t,n]of e.entries())this._extrusionColor[t]=new W(n)}else this._extrusionColor=new W(e)}get currentToolColor(){return this._extrusionColor===void 0?e.defaultExtrusionColor:this._extrusionColor instanceof W?this._extrusionColor:this._extrusionColor[this.state.t]??e.defaultExtrusionColor}get backgroundColor(){return this._backgroundColor}set backgroundColor(e){this._backgroundColor=new W(e),this.scene.background=this._backgroundColor}get travelColor(){return this._travelColor}set travelColor(e){this._travelColor=new W(e)}get topLayerColor(){return this._topLayerColor}set topLayerColor(e){this._topLayerColor=e===void 0?void 0:new W(e)}get lastSegmentColor(){return this._lastSegmentColor}set lastSegmentColor(e){this._lastSegmentColor=e===void 0?void 0:new W(e)}get layers(){return[this.parser.preamble].concat(this.parser.layers.concat())}get maxLayerIndex(){return(this.endLayer??this.layers.length)-1}get minLayerIndex(){return this.singleLayerMode?this.maxLayerIndex:(this.startLayer??0)-1}animate(){var e;this.animationFrameId=requestAnimationFrame((()=>this.animate())),this.controls.update(),this.renderer.render(this.scene,this.camera),(e=this.stats)==null||e.update()}processGCode(e){this.parser.parseGCode(e),this.render()}initScene(){for(;this.scene.children.length>0;)this.scene.remove(this.scene.children[0]);for(;this.disposables.length>0;){let e=this.disposables.pop();e&&e.dispose()}if(this.debug&&this.buildVolume){let e=new fe(Math.max(this.buildVolume.x/2,this.buildVolume.y/2)+20);this.scene.add(e)}if(this.buildVolume&&this.drawBuildVolume(),this.renderTubes){console.warn(`Volumetric rendering is experimental. It may not work as expected or change in the future.`);let e=new R(13421772,.3*Math.PI),t=new ne(16777215,Math.PI,void 0,.001);t.position.set(0,500,500),this.scene.add(e),this.scene.add(t)}}createGroup(e){let t=new ge;return t.name=e,t.quaternion.setFromEuler(new pe(-Math.PI/2,0,0)),this.buildVolume?t.position.set(-this.buildVolume.x/2,0,this.buildVolume.y/2):t.position.set(-100,0,100),t}render(){let e=performance.now();this.group=this.createGroup(`allLayers`),this.state=_t.initial,this.initScene();for(let e=0;e<this.layers.length;e++)this.renderLayer(e);this.batchGeometries(),this.scene.add(this.group),this.renderer.render(this.scene,this.camera),this._lastRenderTime=performance.now()-e}renderAnimated(e=1){return Re(this,void 0,void 0,(function*(){return this.initScene(),this.renderLayerIndex=0,this.renderFrameLoop(e>0?e:1)}))}renderFrameLoop(e){return new Promise((t=>{let n=()=>{this.renderLayerIndex>this.layers.length-1?t():(this.renderFrame(e),requestAnimationFrame(n))};n()}))}renderFrame(e){this.group=this.createGroup(`layer`+this.renderLayerIndex);for(let t=0;t<e&&this.renderLayerIndex+t<this.layers.length;t++)this.renderLayer(this.renderLayerIndex),this.renderLayerIndex++;this.batchGeometries(),this.scene.add(this.group)}renderLayer(e){if(e>this.maxLayerIndex)return;let t=this.layers[e],n={extrusion:[],travel:[],z:this.state.z,height:t.height};for(let r of t.commands)if(r.gcode!=`g20`){if(r.gcode.startsWith(`t`)){this.doRenderExtrusion(n,e),n.extrusion=[];let t=r;this.state.t=t.toolIndex}else if([`g0`,`g00`,`g1`,`g01`,`g2`,`g02`,`g3`,`g03`].indexOf(r.gcode)>-1){let t=r,i={x:t.params.x??this.state.x,y:t.params.y??this.state.y,z:t.params.z??this.state.z,r:t.params.r??this.state.r,e:t.params.e??this.state.e,i:t.params.i??this.state.i,j:t.params.j??this.state.j,t:this.state.t};if(e>=this.minLayerIndex){let e=(t.params.e??0)>0||this.nonTravelmoves.indexOf(r.gcode)>-1;(i.x!=this.state.x||i.y!=this.state.y||i.z!=this.state.z)&&(e&&this.renderExtrusion||!e&&this.renderTravel)&&(r.gcode==`g2`||r.gcode==`g3`||r.gcode==`g02`||r.gcode==`g03`?this.addArcSegment(n,this.state,i,e,r.gcode==`g2`||r.gcode==`g02`):this.addLineSegment(n,this.state,i,e))}this.state.x=i.x,this.state.y=i.y,this.state.z=i.z,this.beyondFirstMove||=!0}}else this.setInches();this.doRenderExtrusion(n,e)}doRenderExtrusion(e,t){if(this.renderExtrusion){let n=this.currentToolColor;if(!this.singleLayerMode&&!this.renderTubes&&!this.disableGradient){let e=.1+.7*t/this.layers.length;n.getHSL(vt),n=new W().setHSL(vt.h,vt.s,e)}if(t==this.layers.length-1){let t=this._topLayerColor??n,r=this._lastSegmentColor??t,i=e.extrusion.splice(-3),a=e.extrusion.splice(-3);this.renderTubes?(this.addTubeLine(e.extrusion,t.getHex(),e.height),this.addTubeLine([...a,...i],r.getHex(),e.height)):(this.addLine(e.extrusion,t.getHex()),this.addLine([...a,...i],r.getHex()))}else this.renderTubes?this.addTubeLine(e.extrusion,n.getHex(),e.height):this.addLine(e.extrusion,n.getHex())}this.renderTravel&&this.addLine(e.travel,this._travelColor.getHex())}setInches(){this.beyondFirstMove?console.warn(`Switching units after movement is already made is discouraged and is not supported.`):this.inches=!0}drawBuildVolume(){if(!this.buildVolume)return;this.scene.add(new dt(this.buildVolume.x,10,this.buildVolume.y,10));let e=ft(this.buildVolume.x,this.buildVolume.z,this.buildVolume.y,8947848);e.position.setY(this.buildVolume.z/2),this.scene.add(e)}clear(){this.resetState(),this.parser=new Ue(this.minLayerThreshold)}resetState(){var e;this.startLayer=1,this.endLayer=1/0,this.singleLayerMode=!1,this.beyondFirstMove=!1,this.state=_t.initial,(e=this.devGui)==null||e.reset(),this._geometries={}}resize(){let[e,t]=[this.canvas.offsetWidth,this.canvas.offsetHeight];this.camera.aspect=e/t,this.camera.updateProjectionMatrix(),this.renderer.setPixelRatio(window.devicePixelRatio),this.renderer.setSize(e,t,!1)}addLineSegment(e,t,n,r){(r?e.extrusion:e.travel).push(t.x,t.y,t.z,n.x,n.y,n.z)}addArcSegment(e,t,n,r,i){let a=r?e.extrusion:e.travel,o=t.x,s=t.y,c=t.z,l=n.x,u=n.y,d=n.z,f=n.r,p=n.i,m=n.j;if(f){let e=l-o,t=u-s,n=Math.sqrt((e/2)**2+(t/2)**2);f=Math.max(f,n);let r=e**2+t**2,a=f**2-r/4,c=Math.sqrt(a/r);(i&&f<0||!i&&f>0)&&(c=-c),p=e/2+t*c,m=t/2-e*c}let h=o==l&&s==u,g=o+p,_=s+m,v=Math.sqrt(p*p+m*m),y=Math.atan2(-m,-p),b=Math.atan2(u-_,l-g),x;h?x=2*Math.PI:(x=i?y-b:b-y,x<0&&(x+=2*Math.PI));let S=v*x/1.8;this.inches&&(S*=25),S<1&&(S=1);let C=x/S;C*=i?-1:1;let w=[];w.push({x:o,y:s,z:c});let T=(c-d)/S,E=o,D=s,O=c,k=y;for(let e=0;e<S-1;e++)k+=C,E=g+v*Math.cos(k),D=_+v*Math.sin(k),O+=T,w.push({x:E,y:D,z:O});w.push({x:n.x,y:n.y,z:n.z});for(let e=0;e<w.length-1;e++)a.push(w[e].x,w[e].y,w[e].z,w[e+1].x,w[e+1].y,w[e+1].z)}addLine(e,t){var n;if(typeof this.lineWidth==`number`&&this.lineWidth>0)return void this.addThickLine(e,t);let r=new B;r.setAttribute(`position`,new V(e,3)),this.disposables.push(r);let i=new E({color:t});this.disposables.push(i);let a=new P(r,i);(n=this.group)==null||n.add(a)}addTubeLine(e,t,n=.2){let r=[],i=[];for(let t=0;t<e.length;t+=6){let n=e.slice(t,t+9),a=new F(n[0],n[1],n[2]),o=new F(n[3],n[4],n[5]),s=new F(n[6],n[7],n[8]);r.push(a),o.equals(s)||(r.push(o),i.push(r),r=[])}i.forEach((e=>{var r;let i=new gt(e,this.extrusionWidth,this.lineHeight||n,4);(r=this._geometries)[t]||(r[t]=[]),this._geometries[t].push(i)}))}addThickLine(e,t){var n;if(!e.length||!this.lineWidth)return;let r=new et;this.disposables.push(r);let i=new Ze({color:t,linewidth:this.lineWidth/(1e3*window.devicePixelRatio)});this.disposables.push(i),r.setPositions(e);let a=new ut(r,i);(n=this.group)==null||n.add(a)}dispose(){this.disposables.forEach((e=>e.dispose())),this.disposables=[],this.controls.dispose(),this.renderer.dispose(),this.cancelAnimation()}cancelAnimation(){this.animationFrameId!==void 0&&cancelAnimationFrame(this.animationFrameId),this.animationFrameId=void 0}_enableDropHandler(){console.warn(`Drag and drop is deprecated as a library feature. See the demo how to implement your own.`),this.canvas.addEventListener(`dragover`,(e=>{e.stopPropagation(),e.preventDefault(),e.dataTransfer&&(e.dataTransfer.dropEffect=`copy`),this.canvas.classList.add(`dragging`)})),this.canvas.addEventListener(`dragleave`,(e=>{e.stopPropagation(),e.preventDefault(),this.canvas.classList.remove(`dragging`)})),this.canvas.addEventListener(`drop`,(e=>Re(this,void 0,void 0,(function*(){e.stopPropagation(),e.preventDefault(),this.canvas.classList.remove(`dragging`);let t=(e.dataTransfer?.files??[])[0];this.clear(),yield this._readFromStream(t.stream()),this.render()}))))}batchGeometries(){if(this._geometries)for(let e in this._geometries){let t=this.createBatchMesh(parseInt(e));for(;this._geometries[e].length>0;){let n=this._geometries[e].pop();t.addGeometry(n)}}}createBatchMesh(e){var t;let n=this._geometries[e],r=new w({color:e,wireframe:this._wireframe});this.disposables.push(r);let i=n.reduce(((e,t)=>3*t.attributes.position.count+e),0),a=new he(n.length,i,void 0,r);return this.disposables.push(a),(t=this.group)==null||t.add(a),a}_readFromStream(e){return Re(this,void 0,void 0,(function*(){let t=e.getReader(),n,r=``,i=0;do{console.debug(`reading from stream`),n=yield t.read(),i+=n.value?.length??0;let e=(a=n.value,new TextDecoder(`utf-8`).decode(a)),o=e.lastIndexOf(`
`),s=e.slice(0,o);this.parser.parseGCode(r+s),r=e.slice(o)}while(!n.done);var a;console.debug(`read from stream`,i)}))}initGui(){typeof this.devMode==`boolean`&&!0===this.devMode?this.devGui=new ht(this):typeof this.devMode==`object`&&(this.devGui=new ht(this,this.devMode))}initStats(){this.stats&&(typeof this.devMode==`object`&&(this.statsContainer=this.devMode.statsContainer),(this.statsContainer??document.body).appendChild(this.stats.dom),this.stats.dom.classList.add(`stats`),this.initGui())}};yt.defaultExtrusionColor=new W(`hotpink`);var $=n();function bt({gcodeUrl:e,buildVolume:t={x:256,y:256,z:256},filamentColors:n,className:s=``}){let{t:c}=a(),l=(0,G.useRef)(null),u=(0,G.useRef)(null),d=(0,G.useRef)(null),p=(0,G.useRef)(!1),[m,h]=(0,G.useState)(!0),[g,v]=(0,G.useState)(null),[y,b]=(0,G.useState)(!1),[x,S]=(0,G.useState)(!1),[w,T]=(0,G.useState)(0),[E,D]=(0,G.useState)(0),O=(0,G.useMemo)(()=>JSON.stringify(n),[n]);(0,G.useEffect)(()=>{if(!l.current||p.current)return;p.current=!0;let r=l.current;if(!ue()){S(!0),h(!1);return}let i=r.parentElement?.getBoundingClientRect();i&&(r.width=i.width,r.height=i.height);let a=n&&n.length>1,s=n?.[0]||`#00ae42`,c=new yt({canvas:r,buildVolume:t,backgroundColor:1710618,extrusionColor:a?n:s,disableGradient:!0,lineHeight:.2,lineWidth:2,renderTravel:!1,renderExtrusion:!0});u.current=c;let f={},m=o();m&&(f.Authorization=`Bearer ${m}`),fetch(e,{headers:f}).then(async e=>{if(!e.ok)throw e.status===404&&(await e.json().catch(()=>({}))).detail?.includes(`sliced`)?(b(!0),Error(`not_sliced`)):Error(`Failed to load G-code`);return e.text()}).then(e=>{let t=new Set,r=/^(\s*)T(\d+)(\s*;.*)?$/gim,i;for(;(i=r.exec(e))!==null;){let e=parseInt(i[2],10);e<=15&&t.add(e)}let a=new Map,o=Array.from(t).sort((e,t)=>e-t);o.forEach((e,t)=>{a.set(e,t%8)});let s=[];o.forEach((e,t)=>{let r=n?.[e]||`#00ae42`;s[t%8]=r});let l=e.split(`
`).map(e=>{let t=e.match(/^(\s*)T(\d+)(\s*;.*)?$/i);if(t){let n=parseInt(t[2],10);if(n>15)return`; FILTERED: ${e.trim()}`;let r=a.get(n)??0;return`${t[1]}T${r}${t[3]||``}`}return e}).join(`
`);s.length>0&&(c.extrusionColor=s),c.processGCode(l);let u=c.layers?.length||0;D(u),T(u),c.render(),h(!1)}).catch(e=>{e.message!==`not_sliced`&&v(e.message),h(!1)});let g=()=>{if(r.parentElement&&u.current){let e=r.parentElement.getBoundingClientRect();r.width=e.width,r.height=e.height,u.current.resize()}};return window.addEventListener(`resize`,g),()=>{window.removeEventListener(`resize`,g),d.current&&cancelAnimationFrame(d.current),u.current&&=(u.current.dispose(),null),p.current=!1}},[e,O]);let k=(0,G.useCallback)(e=>{if(!u.current)return;let t=Math.max(1,Math.min(e,E));T(t),d.current&&cancelAnimationFrame(d.current),d.current=requestAnimationFrame(()=>{u.current&&(u.current.endLayer=t,u.current.render())})},[E]);return(0,$.jsxs)(`div`,{className:`relative flex flex-col h-full ${s}`,children:[(0,$.jsxs)(`div`,{className:`flex-1 relative bg-bambu-dark rounded-lg overflow-hidden`,children:[(0,$.jsx)(`canvas`,{ref:l,className:`w-full h-full`}),m&&(0,$.jsx)(`div`,{className:`absolute inset-0 flex items-center justify-center bg-bambu-dark/80`,children:(0,$.jsxs)(`div`,{className:`text-center`,children:[(0,$.jsx)(_,{className:`w-8 h-8 animate-spin text-bambu-green mx-auto mb-2`}),(0,$.jsx)(`p`,{className:`text-bambu-gray text-sm`,children:c(`orders.runtimeInterface.loadingGCode`)})]})}),y&&(0,$.jsx)(`div`,{className:`absolute inset-0 flex items-center justify-center bg-bambu-dark/80`,children:(0,$.jsxs)(`div`,{className:`text-center max-w-sm px-4`,children:[(0,$.jsx)(xe,{className:`w-12 h-12 text-bambu-gray mx-auto mb-3`}),(0,$.jsx)(`p`,{className:`text-white font-medium mb-2`,children:c(`orders.runtimeInterface.gCodeNotAvailable`)}),(0,$.jsx)(`p`,{className:`text-bambu-gray text-sm`,children:c(`orders.runtimeInterface.thisFileHasnTBeenSlicedYetGCodePreviewIsOnlyAvailableAfterSlicingInBam`)})]})}),x&&(0,$.jsx)(`div`,{className:`absolute inset-0 flex items-center justify-center bg-bambu-dark/80`,children:(0,$.jsx)(`div`,{className:`text-center text-bambu-gray max-w-sm px-4`,children:(0,$.jsx)(`p`,{className:`text-sm`,children:c(`common.webglUnavailable`)})})}),g&&!y&&(0,$.jsx)(`div`,{className:`absolute inset-0 flex items-center justify-center bg-bambu-dark/80`,children:(0,$.jsx)(`div`,{className:`text-center text-red-400`,children:(0,$.jsx)(`p`,{className:`text-sm`,children:g})})})]}),!m&&!g&&!y&&E>0&&(0,$.jsx)(`div`,{className:`mt-4 px-2`,children:(0,$.jsxs)(`div`,{className:`flex items-center gap-3`,children:[(0,$.jsx)(C,{className:`w-4 h-4 text-bambu-gray flex-shrink-0`}),(0,$.jsx)(`button`,{onClick:()=>k(w-1),disabled:w<=1,className:`p-1 rounded hover:bg-bambu-dark-tertiary disabled:opacity-30 disabled:cursor-not-allowed`,children:(0,$.jsx)(r,{className:`w-4 h-4`})}),(0,$.jsx)(f,{min:1,max:E,value:w,onChange:e=>{k(parseInt(e.target.value,10))},className:`flex-1 h-2 bg-bambu-dark-tertiary rounded-lg appearance-none cursor-pointer accent-bambu-green`}),(0,$.jsx)(`button`,{onClick:()=>k(w+1),disabled:w>=E,className:`p-1 rounded hover:bg-bambu-dark-tertiary disabled:opacity-30 disabled:cursor-not-allowed`,children:(0,$.jsx)(i,{className:`w-4 h-4`})}),(0,$.jsxs)(`span`,{className:`text-sm text-bambu-gray min-w-[80px] text-right`,children:[w,` / `,E]})]})})]})}function xt({folderId:e,onClose:t,onUploadComplete:n,onFileUploaded:r,autoUpload:i,validateFile:o,accept:c,initialFiles:f,allowBetaRawGcode:C=!1,allowBetaBgcode:w=!1}){let{t:T}=a(),[E,D]=(0,G.useState)([]),[O,k]=(0,G.useState)(!1),[A,j]=(0,G.useState)(!1),[M,ee]=(0,G.useState)(!0),[te,ne]=(0,G.useState)(!1),[N,re]=(0,G.useState)(!0),[ie,ae]=(0,G.useState)(!1),[P,F]=(0,G.useState)(null),oe=(0,G.useRef)(null),I=e=>{e.preventDefault(),k(!0)},se=e=>{e.preventDefault(),k(!1)},L=e=>{e.preventDefault(),k(!1),V(Array.from(e.dataTransfer.files))},ce=e=>{e.target.files&&V(Array.from(e.target.files))},R=(e,t)=>{D(n=>n.map(n=>n.file===e?{...n,...t}:n))},z=e=>C&&(e.name.toLowerCase().endsWith(`.gcode`)||w&&m(e.name)),B=async i=>{j(!0);for(let t of i)if(t.status===`pending`){R(t.file,{status:`uploading`});try{if(t.isZip){let n=await s.extractZipFile(t.file,e,M,te,N);R(t.file,{status:n.errors.length>0&&n.extracted===0?`error`:`success`,extractedCount:n.extracted,error:n.errors.length>0?T(`fileManager.zipFilesFailed`,`{{count}} files failed`,{count:n.errors.length}):void 0})}else{let n=ie&&z(t.file)?await s.uploadLibraryFile(t.file,e,N,!0):await s.uploadLibraryFile(t.file,e,N);R(t.file,{status:`success`});let i=r?.(n);if(i){F(i),D([]),j(!1);return}}}catch(e){R(t.file,{status:`error`,error:e instanceof Error?e.message:T(`fileManager.uploadFailed`,`Upload failed`)})}}j(!1),n(),D(e=>(e.some(e=>e.status===`error`)||t(),e))},V=e=>{if(F(null),o)for(let t of e){let e=o(t);if(e){F(e);return}}let t=e.map(e=>({file:e,status:`pending`,isZip:e.name.toLowerCase().endsWith(`.zip`),is3mf:e.name.toLowerCase().endsWith(`.3mf`)}));D(e=>[...e,...t]),i&&e.length>0&&B(t)},le=e=>{D(t=>t.filter((t,n)=>n!==e))},ue=(0,G.useRef)(!1);(0,G.useEffect)(()=>{ue.current||f&&f.length!==0&&(ue.current=!0,V(f))},[]);let de=E.some(e=>e.status===`pending`&&z(e.file)),H=E.some(e=>e.isZip&&e.status===`pending`),fe=E.some(e=>e.file.name.toLowerCase().endsWith(`.stl`)&&e.status===`pending`),pe=E.some(e=>e.is3mf&&e.status===`pending`),U=E.filter(e=>e.status===`pending`).length,W=E.length>0&&U===0&&!A;return(0,$.jsx)(`div`,{className:`fixed inset-0 bg-black/70 flex items-center justify-center z-50 p-4`,children:(0,$.jsxs)(`div`,{className:`bg-bambu-dark-secondary rounded-lg w-full max-w-lg border border-bambu-dark-tertiary`,children:[(0,$.jsxs)(`div`,{className:`p-4 border-b border-bambu-dark-tertiary flex items-center justify-between`,children:[(0,$.jsx)(`h2`,{className:`text-lg font-semibold text-white`,children:T(`fileManager.uploadFiles`)}),(0,$.jsx)(`button`,{onClick:t,className:`p-1 hover:bg-bambu-dark rounded`,children:(0,$.jsx)(l,{className:`w-5 h-5 text-bambu-gray`})})]}),(0,$.jsxs)(`div`,{className:`p-4 space-y-4`,children:[(0,$.jsxs)(`div`,{onDragOver:I,onDragLeave:se,onDrop:L,onClick:()=>oe.current?.click(),className:`border-2 border-dashed rounded-lg p-8 text-center cursor-pointer transition-colors ${O?`border-bambu-green bg-bambu-green/10`:`border-bambu-dark-tertiary hover:border-bambu-green/50`}`,children:[(0,$.jsx)(S,{className:`w-10 h-10 mx-auto mb-3 ${O?`text-bambu-green`:`text-bambu-gray`}`}),(0,$.jsx)(`p`,{className:`text-white font-medium`,children:T(O?`fileManager.dropFilesHere`:`fileManager.dragDropFiles`)}),(0,$.jsx)(`p`,{className:`text-sm text-bambu-gray mt-1`,children:T(`fileManager.orClickToBrowse`)}),(0,$.jsx)(`p`,{className:`text-xs text-bambu-gray/70 mt-2`,children:T(`fileManager.allFileTypesSupported`)})]}),(0,$.jsx)(d,{ref:oe,multiple:!0,accept:c,className:`hidden`,onChange:ce}),de&&(0,$.jsx)(u,{label:T(`fileManager.betaRawGcode`),checked:ie,onCheckedChange:ae,disabled:A}),H&&(0,$.jsx)(`div`,{className:`p-3 bg-blue-50 dark:bg-blue-500/10 border border-blue-300 dark:border-blue-500/30 rounded-lg`,children:(0,$.jsxs)(`div`,{className:`flex items-start gap-3`,children:[(0,$.jsx)(y,{className:`w-5 h-5 text-blue-600 dark:text-blue-400 mt-0.5 flex-shrink-0`}),(0,$.jsxs)(`div`,{className:`flex-1`,children:[(0,$.jsx)(`p`,{className:`text-sm text-blue-700 dark:text-blue-300 font-medium`,children:T(`fileManager.zipFilesDetected`)}),(0,$.jsx)(`p`,{className:`text-xs text-blue-700/80 dark:text-blue-300/70 mt-1`,children:T(`fileManager.zipExtractOptions`)}),(0,$.jsxs)(`label`,{className:`flex items-center gap-2 mt-2 cursor-pointer`,children:[(0,$.jsx)(u,{checked:M,onChange:e=>ee(e.target.checked)}),(0,$.jsx)(`span`,{className:`text-sm text-white`,children:T(`fileManager.preserveZipStructure`)})]}),(0,$.jsxs)(`label`,{className:`flex items-center gap-2 mt-2 cursor-pointer`,children:[(0,$.jsx)(u,{checked:te,onChange:e=>ne(e.target.checked)}),(0,$.jsx)(`span`,{className:`text-sm text-white`,children:T(`fileManager.createFolderFromZip`)})]})]})]})}),pe&&(0,$.jsx)(`div`,{className:`p-3 bg-purple-50 dark:bg-purple-500/10 border border-purple-300 dark:border-purple-500/30 rounded-lg`,children:(0,$.jsxs)(`div`,{className:`flex items-start gap-3`,children:[(0,$.jsx)(b,{className:`w-5 h-5 text-purple-600 dark:text-purple-400 mt-0.5 flex-shrink-0`}),(0,$.jsxs)(`div`,{className:`flex-1`,children:[(0,$.jsx)(`p`,{className:`text-sm text-purple-700 dark:text-purple-300 font-medium`,children:T(`fileManager.threemfDetected`)}),(0,$.jsx)(`p`,{className:`text-xs text-purple-700/80 dark:text-purple-300/70 mt-1`,children:T(`fileManager.threemfExtractionInfo`)})]})]})}),(fe||H)&&(0,$.jsx)(`div`,{className:`p-3 bg-bambu-green/10 border border-bambu-green/30 rounded-lg`,children:(0,$.jsxs)(`div`,{className:`flex items-start gap-3`,children:[(0,$.jsx)(x,{className:`w-5 h-5 text-bambu-green mt-0.5 flex-shrink-0`}),(0,$.jsxs)(`div`,{className:`flex-1`,children:[(0,$.jsx)(`p`,{className:`text-sm text-bambu-green font-medium`,children:T(`fileManager.stlThumbnailGeneration`)}),(0,$.jsx)(`p`,{className:`text-xs text-bambu-green/70 mt-1`,children:T(H&&!fe?`fileManager.zipMayContainStl`:`fileManager.thumbnailsCanBeGenerated`)}),(0,$.jsxs)(`label`,{className:`flex items-center gap-2 mt-2 cursor-pointer`,children:[(0,$.jsx)(u,{checked:N,onChange:e=>re(e.target.checked)}),(0,$.jsx)(`span`,{className:`text-sm text-white`,children:T(`fileManager.generateThumbnailsForStl`)})]})]})]})}),E.length>0&&(0,$.jsx)(`div`,{className:`max-h-48 overflow-y-auto space-y-2`,children:E.map((e,t)=>(0,$.jsxs)(`div`,{className:`flex items-center gap-3 p-2 bg-bambu-dark rounded-lg`,children:[e.isZip?(0,$.jsx)(y,{className:`w-4 h-4 text-blue-600 dark:text-blue-400 flex-shrink-0`}):(0,$.jsx)(g,{className:`w-4 h-4 text-bambu-gray flex-shrink-0`}),(0,$.jsxs)(`div`,{className:`flex-1 min-w-0`,children:[(0,$.jsx)(`p`,{className:`text-sm text-white truncate`,children:e.file.name}),(0,$.jsxs)(`p`,{className:`text-xs text-bambu-gray`,children:[(e.file.size/1024/1024).toFixed(2),` MB`,e.isZip&&e.status===`pending`&&(0,$.jsxs)(`span`,{className:`text-blue-700 dark:text-blue-400 ml-2`,children:[`• `,T(`fileManager.willBeExtracted`)]}),e.extractedCount!==void 0&&(0,$.jsxs)(`span`,{className:`text-green-700 dark:text-green-400 ml-2`,children:[`• `,T(`fileManager.filesExtracted`,{count:e.extractedCount})]})]}),e.status===`error`&&e.error&&(0,$.jsx)(`p`,{className:`text-xs text-red-700 dark:text-red-400 mt-1 break-words`,children:e.error})]}),e.status===`pending`&&(0,$.jsx)(`button`,{onClick:()=>le(t),className:`p-1 hover:bg-bambu-dark-tertiary rounded`,children:(0,$.jsx)(l,{className:`w-4 h-4 text-bambu-gray`})}),e.status===`uploading`&&(0,$.jsx)(_,{className:`w-4 h-4 text-bambu-green animate-spin`}),e.status===`success`&&(0,$.jsx)(p,{className:`w-4 h-4 text-green-500`}),e.status===`error`&&(0,$.jsx)(`span`,{title:e.error,children:(0,$.jsx)(h,{className:`w-4 h-4 text-red-500`})})]},t))}),P&&(0,$.jsx)(`div`,{className:`p-3 bg-red-50 dark:bg-red-500/10 border border-red-300 dark:border-red-500/30 rounded-lg`,children:(0,$.jsxs)(`div`,{className:`flex items-start gap-3`,children:[(0,$.jsx)(h,{className:`w-5 h-5 text-red-600 dark:text-red-400 mt-0.5 flex-shrink-0`}),(0,$.jsx)(`p`,{className:`text-sm text-red-700 dark:text-red-300`,children:P})]})})]}),(0,$.jsxs)(`div`,{className:`p-4 border-t border-bambu-dark-tertiary flex justify-end gap-2`,children:[(0,$.jsx)(v,{variant:`secondary`,onClick:t,children:T(`common.cancel`)}),!W&&(0,$.jsx)(v,{onClick:()=>B(E),disabled:U===0||A,children:A?(0,$.jsxs)($.Fragment,{children:[(0,$.jsx)(_,{className:`w-4 h-4 mr-2 animate-spin`}),T(`fileManager.uploading`)]}):(0,$.jsxs)($.Fragment,{children:[(0,$.jsx)(S,{className:`w-4 h-4 mr-2`}),T(`common.upload`),` `,U>0?`(${U})`:``]})})]})]})})}export{bt as n,xt as t};