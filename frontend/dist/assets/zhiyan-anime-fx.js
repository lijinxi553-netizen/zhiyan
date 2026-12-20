/* 知言二次元灵动粒子：星光+樱花瓣，克制流畅，尊重 reduced-motion */
(function(){
"use strict";
if(window.__zhiyanFxLoaded) return; window.__zhiyanFxLoaded=true;
if(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches) return;
function init(){
  var c=document.createElement("canvas");
  c.style.cssText="position:fixed;inset:0;z-index:0;pointer-events:none;";
  document.body.appendChild(c);
  var ctx=c.getContext("2d"), W,H,parts=[];
  function resize(){W=c.width=innerWidth;H=c.height=innerHeight;}
  resize(); addEventListener("resize",resize);
  var N=Math.min(42,Math.max(18,innerWidth/36|0));
  for(var i=0;i<N;i++) parts.push(spawn(true));
  function spawn(any){
    return {x:Math.random()*W,y:any?Math.random()*H:-16,r:2+Math.random()*4.5,
      vy:.25+Math.random()*.55,vx:-.25+Math.random()*.5,ph:Math.random()*6.28,
      petal:Math.random()<.45,hue:(window.__zyPalette||["247,168,196","183,166,232"])[Math.random()<.6?0:1]};
  }
  var last=0;
  function tick(ts){
    requestAnimationFrame(tick);
    if(ts-last<33) return; last=ts;
    ctx.clearRect(0,0,W,H);
    for(var i=0;i<parts.length;i++){var p=parts[i];
      p.ph+=.02; p.y+=p.vy; p.x+=p.vx+Math.sin(p.ph)*.35;
      if(p.y>H+18||p.x<-18||p.x>W+18) parts[i]=spawn(false);
      ctx.save(); ctx.translate(p.x,p.y); ctx.rotate(p.ph);
      ctx.fillStyle="rgba("+p.hue+",.55)";
      if(p.petal){ctx.beginPath();ctx.ellipse(0,0,p.r,p.r*.62,0,0,6.29);ctx.fill();}
      else{ctx.beginPath();
        for(var k=0;k<4;k++){ctx.rotate(Math.PI/2);ctx.moveTo(0,0);ctx.quadraticCurveTo(p.r*.28,-p.r*.28,0,-p.r*1.5);ctx.quadraticCurveTo(-p.r*.28,-p.r*.28,0,0);}
        ctx.fill();}
      ctx.restore();
    }
  }
  requestAnimationFrame(tick);
}
if(document.readyState==="loading") document.addEventListener("DOMContentLoaded",init); else init();
})();

/* 主题切换：背景+配色一起换，localStorage 记住 */
(function(){
"use strict";
var THEMES=[
 {id:"sakura",name:"粉桃樱花",icon:"🌸",dot:"linear-gradient(135deg,#f7a8c4,#b7a6e8,#8ec9f2)",pal:["247,168,196","183,166,232"]},
 {id:"starry",name:"星夜紫蓝",icon:"🌙",dot:"linear-gradient(135deg,#3a2a7a,#7a5fe0,#4a90d9)",pal:["200,180,255","140,200,255"]},
 {id:"matcha",name:"抹茶奶绿",icon:"🍵",dot:"linear-gradient(135deg,#a8d88a,#e8f0a8,#f2d98a)",pal:["160,215,140","240,220,150"]},
 {id:"mint",name:"海盐薄荷",icon:"🫧",dot:"linear-gradient(135deg,#7ad0c2,#8ec9f2,#c8f2e8)",pal:["130,225,205","150,210,250"]}
];
function apply(id){
  var t=THEMES.filter(function(x){return x.id===id})[0]||THEMES[0];
  document.documentElement.setAttribute("data-theme",t.id);
  window.__zyPalette=t.pal;
  try{localStorage.setItem("zhiyan_theme",t.id)}catch(e){}
  var items=document.querySelectorAll("#zy-theme-switch .zy-ts-item");
  items.forEach(function(el){el.classList.toggle("on",el.dataset.theme===t.id)});
  var cur=document.getElementById("zy-ts-cur");
  if(cur) cur.textContent=t.icon+" "+t.name;
}
var saved="sakura";
try{saved=localStorage.getItem("zhiyan_theme")||"sakura"}catch(e){}
apply(saved);
function init(){
  if(document.getElementById("zy-theme-switch")) return;
  var box=document.createElement("div"); box.id="zy-theme-switch";
  var html='<div class="zy-ts-panel"><div class="zy-ts-title">✦ 切换主题 ✦</div>';
  THEMES.forEach(function(t){
    html+='<button class="zy-ts-item" data-theme="'+t.id+'"><span class="zy-ts-dot" style="background:'+t.dot+'"></span>'+t.icon+" "+t.name+'<span class="zy-ts-check">♡</span></button>';
  });
  html+='</div><button class="zy-ts-btn" id="zy-ts-toggle">🎨 <span id="zy-ts-cur"></span></button>';
  box.innerHTML=html;
  document.body.appendChild(box);
  apply(document.documentElement.getAttribute("data-theme")||saved);
  document.getElementById("zy-ts-toggle").addEventListener("click",function(e){
    e.stopPropagation(); box.classList.toggle("open");
  });
  box.querySelectorAll(".zy-ts-item").forEach(function(el){
    el.addEventListener("click",function(){apply(el.dataset.theme); box.classList.remove("open");});
  });
  document.addEventListener("click",function(e){ if(!box.contains(e.target)) box.classList.remove("open"); });
  document.addEventListener("keydown",function(e){ if(e.key==="Escape") box.classList.remove("open"); });
}
if(document.readyState==="loading") document.addEventListener("DOMContentLoaded",init); else init();
})();
