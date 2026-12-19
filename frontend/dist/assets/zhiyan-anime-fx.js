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
      petal:Math.random()<.45,hue:Math.random()<.6?"247,168,196":"183,166,232"};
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
