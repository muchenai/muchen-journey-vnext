import{a as C,b as Ye,d as Ke,e as X}from"./chunk-GK52V2GQ.js";var Be=C(Ke());var V=C(Ye());var N=C(X()),je=`#version 300 es
in vec2 aPosition;
uniform vec2 uTexel;
out vec2 vUv;
out vec2 vL;
out vec2 vR;
out vec2 vT;
out vec2 vB;
void main() {
  vUv = aPosition * 0.5 + 0.5;
  vL = vUv - vec2(uTexel.x, 0.0);
  vR = vUv + vec2(uTexel.x, 0.0);
  vT = vUv + vec2(0.0, uTexel.y);
  vB = vUv - vec2(0.0, uTexel.y);
  gl_Position = vec4(aPosition, 0.0, 1.0);
}`,U=`#version 300 es
precision highp float;
precision highp sampler2D;
in vec2 vUv;
in vec2 vL;
in vec2 vR;
in vec2 vT;
in vec2 vB;
out vec4 outColor;
`,Qe=`${U}
uniform sampler2D uTarget;
uniform float uAspect;
uniform vec2 uA;
uniform vec2 uB;
uniform float uRadius;
uniform float uWide;
uniform vec3 uValue;
uniform float uMode;
uniform float uStrength;
float erf(float x) {
  float x2 = x * x;
  float a = 0.147;
  return sign(x) * sqrt(1.0 - exp(-x2 * (1.2732395 + a * x2) / (1.0 + a * x2)));
}
float sweep(float along, float length, float across, float radius) {
  return exp(-across * across / (radius * radius)) * 0.5 * (erf(along / radius) - erf((along - length) / radius));
}
void main() {
  vec2 p = vec2(vUv.x * uAspect, vUv.y);
  vec2 a = vec2(uA.x * uAspect, uA.y);
  vec2 ab = vec2(uB.x * uAspect, uB.y) - a;
  float len = length(ab);
  vec2 dir = len > 1e-6 ? ab / len : vec2(1.0, 0.0);
  vec2 ap = p - a;
  vec3 base = texture(uTarget, vUv).xyz;
  if (uMode > 1.5) {
    float along = dot(ap, dir);
    float across = dot(ap, vec2(-dir.y, dir.x));
    if (uMode > 2.5) {
      outColor = vec4(mix(base, uValue, sweep(along, len, across, uRadius) * uStrength), 1.0);
      return;
    }
    vec3 add = vec3(uValue.xy * sweep(along, len, across, uRadius), uValue.z * sweep(along, len, across, uWide));
    outColor = vec4(base + add, 1.0);
    return;
  }
  float h = clamp(dot(ap, ab) / max(dot(ab, ab), 1e-9), 0.0, 1.0);
  vec2 d = ap - ab * h;
  float r2 = dot(d, d);
  float falloff = exp(-r2 / (uRadius * uRadius));
  float wide = exp(-r2 / (uWide * uWide));
  vec3 result = uMode > 0.5 ? mix(base, uValue, falloff * uStrength) : base + vec3(uValue.xy * falloff, uValue.z * wide);
  outColor = vec4(result, 1.0);
}`,Je=`${U}
uniform sampler2D uVelocity;
uniform sampler2D uSource;
uniform vec2 uVelocityTexel;
uniform float uDt;
uniform vec4 uDecay;
void main() {
  vec2 coord = vUv - uDt * texture(uVelocity, vUv).xy * uVelocityTexel;
  outColor = texture(uSource, coord) * uDecay;
}`,Ze=`${U}
uniform sampler2D uVelocity;
uniform sampler2D uSource;
uniform sampler2D uForward;
uniform sampler2D uBack;
uniform vec2 uVelocityTexel;
uniform vec2 uSourceTexel;
uniform float uDt;
uniform vec4 uDecay;
void main() {
  vec2 coord = vUv - uDt * texture(uVelocity, vUv).xy * uVelocityTexel;
  vec4 forward = texture(uForward, vUv);
  vec4 corrected = forward + 0.5 * (texture(uSource, vUv) - texture(uBack, vUv));
  vec2 base = (floor(coord / uSourceTexel - 0.5) + 0.5) * uSourceTexel;
  vec4 a = texture(uSource, base);
  vec4 b = texture(uSource, base + vec2(uSourceTexel.x, 0.0));
  vec4 c = texture(uSource, base + vec2(0.0, uSourceTexel.y));
  vec4 d = texture(uSource, base + uSourceTexel);
  vec4 low = min(min(a, b), min(c, d));
  vec4 high = max(max(a, b), max(c, d));
  outColor = clamp(corrected, low, high) * uDecay;
}`,et=`${U}
uniform sampler2D uVelocity;
void main() {
  float left = texture(uVelocity, vL).x;
  float right = texture(uVelocity, vR).x;
  float top = texture(uVelocity, vT).y;
  float bottom = texture(uVelocity, vB).y;
  vec2 center = texture(uVelocity, vUv).xy;
  if (vL.x < 0.0) left = -center.x;
  if (vR.x > 1.0) right = -center.x;
  if (vT.y > 1.0) top = -center.y;
  if (vB.y < 0.0) bottom = -center.y;
  outColor = vec4(0.5 * (right - left + top - bottom), 0.0, 0.0, 1.0);
}`,tt=`${U}
uniform sampler2D uSource;
uniform float uValue;
void main() {
  outColor = texture(uSource, vUv) * uValue;
}`,ot=`${U}
uniform sampler2D uPressure;
uniform sampler2D uDivergence;
void main() {
  float left = texture(uPressure, vL).x;
  float right = texture(uPressure, vR).x;
  float top = texture(uPressure, vT).x;
  float bottom = texture(uPressure, vB).x;
  float divergence = texture(uDivergence, vUv).x;
  outColor = vec4((left + right + bottom + top - divergence) * 0.25, 0.0, 0.0, 1.0);
}`,rt=`${U}
uniform sampler2D uPressure;
uniform sampler2D uVelocity;
void main() {
  float left = texture(uPressure, vL).x;
  float right = texture(uPressure, vR).x;
  float top = texture(uPressure, vT).x;
  float bottom = texture(uPressure, vB).x;
  vec2 velocity = texture(uVelocity, vUv).xy - vec2(right - left, top - bottom);
  outColor = vec4(velocity, 0.0, 1.0);
}`,Pe=`
uniform vec3 uColor;
uniform vec3 uSecondary;
uniform float uIntensity;
uniform float uHotspot;
vec3 shade(vec3 dye) {
  float energy = max(dye.x, 0.0);
  float heat = clamp(dye.y, 0.0, energy);
  float gas = max(dye.z, 0.0);
  float fresh = heat / max(energy, 0.0001);
  vec3 tint = mix(uSecondary, uColor, fresh);
  return (tint * energy + uSecondary * gas + vec3(heat * heat * 0.3 * uHotspot)) * uIntensity;
}
`,it=`${U}${Pe}
uniform sampler2D uDye;
uniform vec2 uDyeTexel;
void main() {
  vec2 o = uDyeTexel * 0.5;
  vec3 light = shade(texture(uDye, vUv + vec2(-o.x, -o.y)).xyz);
  light += shade(texture(uDye, vUv + vec2(o.x, -o.y)).xyz);
  light += shade(texture(uDye, vUv + vec2(-o.x, o.y)).xyz);
  light += shade(texture(uDye, vUv + vec2(o.x, o.y)).xyz);
  outColor = vec4(light * 0.25, 1.0);
}`,nt=`${U}
uniform sampler2D uSource;
uniform vec2 uSourceTexel;
void main() {
  vec2 o = uSourceTexel;
  vec3 color = texture(uSource, vUv).rgb * 4.0;
  color += texture(uSource, vUv + vec2(-o.x, -o.y)).rgb;
  color += texture(uSource, vUv + vec2(o.x, -o.y)).rgb;
  color += texture(uSource, vUv + vec2(-o.x, o.y)).rgb;
  color += texture(uSource, vUv + vec2(o.x, o.y)).rgb;
  outColor = vec4(color / 8.0, 1.0);
}`,at=`${U}
uniform sampler2D uSource;
uniform vec2 uSourceTexel;
void main() {
  vec2 o = uSourceTexel;
  vec3 color = texture(uSource, vUv + vec2(-o.x * 2.0, 0.0)).rgb;
  color += texture(uSource, vUv + vec2(o.x * 2.0, 0.0)).rgb;
  color += texture(uSource, vUv + vec2(0.0, -o.y * 2.0)).rgb;
  color += texture(uSource, vUv + vec2(0.0, o.y * 2.0)).rgb;
  color += texture(uSource, vUv + vec2(-o.x, -o.y)).rgb * 2.0;
  color += texture(uSource, vUv + vec2(o.x, -o.y)).rgb * 2.0;
  color += texture(uSource, vUv + vec2(-o.x, o.y)).rgb * 2.0;
  color += texture(uSource, vUv + vec2(o.x, o.y)).rgb * 2.0;
  outColor = vec4(color / 12.0, 1.0);
}`,ut=`${U}${Pe}
uniform sampler2D uDye;
uniform sampler2D uBloom;
uniform float uGlow;
uniform float uGrain;
uniform float uTime;
uniform float uLight;
float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
void main() {
  vec3 dye = texture(uDye, vUv).xyz;
  vec3 light = shade(dye);
  vec3 bloom = texture(uBloom, vUv).rgb * uGlow;
  float edge = smoothstep(0.0, 0.02, min(min(vUv.x, 1.0 - vUv.x), min(vUv.y, 1.0 - vUv.y)));
  float grain = 1.0 + (hash(gl_FragCoord.xy + fract(uTime * 13.7) * 97.0) - 0.5) * uGrain * 2.0;
  if (uLight > 0.5) {
    float energy = max(dye.x, 0.0);
    float heat = clamp(dye.y, 0.0, energy);
    float gas = max(dye.z, 0.0);
    float fresh = heat / max(energy, 0.0001);
    vec3 tint = mix(uSecondary, uColor, fresh);
    float halo = dot(bloom, vec3(0.2126, 0.7152, 0.0722));
    float density = 1.0 - exp(-((energy * 1.1 + gas * 0.8) * uIntensity + halo * 0.25));
    float tone = dot(tint, vec3(0.2126, 0.7152, 0.0722));
    vec3 ink = tint * min(1.0, 0.5 / max(tone, 0.001)) * mix(0.95, 0.72, smoothstep(0.5, 3.0, energy));
    ink = mix(ink, vec3(1.0), clamp(heat * heat * 0.05 * uHotspot, 0.0, 0.45));
    density = clamp(density * grain, 0.0, 1.0) * edge;
    outColor = vec4(ink * density, density);
  } else {
    vec3 color = 1.0 - exp(-(light + bloom) * grain);
    color *= edge;
    outColor = vec4(color, max(color.r, max(color.g, color.b)));
  }
}`,Ue={low:{sim:96,dye:384},medium:{sim:128,dye:576},high:{sim:160,dye:768}},ct=20,lt=.75,Me=5,ee=(v,h,E)=>Math.min(E,Math.max(h,v)),Fe=(v,h,E)=>{let m=v.createShader(h);return m?(v.shaderSource(m,E),v.compileShader(m),v.getShaderParameter(m,v.COMPILE_STATUS)?m:(v.deleteShader(m),null)):null},st=([v,h,E])=>{let m=Math.max(v,h,E),S=Math.min(v,h,E),R=m-S,M=0;return R>0&&(m===v?M=(h-E)/R%6:m===h?M=(E-v)/R+2:M=(v-h)/R+4),[(M*60+360)%360,m>0?R/m:0,m]},ft=(v,h,E)=>{let m=(v%360+360)%360/60,S=E*h,R=S*(1-Math.abs(m%2-1)),M=E-S,[H,z,q]=m<1?[S,R,0]:m<2?[R,S,0]:m<3?[0,S,R]:m<4?[0,R,S]:m<5?[R,0,S]:[S,0,R];return[H+M,z+M,q+M]},dt=({color:v="#5f8bff",secondaryColor:h,intensity:E=1.3,trailWidth:m=3,linger:S=1.4,glow:R=1.2,hotspot:M=.8,followSpeed:H=.6,grain:z=0,clickBurst:q=!0,quality:te="high",theme:oe="dark",blendMode:Ce,maxDevicePixelRatio:Ve=2,enabled:Ie=!0,children:re,className:ie="",style:Ge,...Oe})=>{let ne=(0,V.useRef)(null),ae=(0,V.useRef)(null),I=(0,V.useRef)(null);I.current={color:String(v),secondaryColor:h?String(h):"",intensity:Math.max(0,E),trailWidth:ee(m,.5,40),linger:ee(S,.1,10),glow:Math.max(0,R),hotspot:Math.max(0,M),followSpeed:ee(H,0,1),grain:Math.max(0,z),clickBurst:q,quality:Ue[te]?te:"high",theme:oe,maxDevicePixelRatio:Ve,enabled:Ie},(0,V.useEffect)(()=>{let P=ne.current,g=ae.current,e=g?.getContext("webgl2",{alpha:!0,premultipliedAlpha:!0,antialias:!1,depth:!1,stencil:!1});if(!P||!g||!e||!e.getExtension("EXT_color_buffer_float"))return;let Y=Fe(e,e.VERTEX_SHADER,je);if(!Y)return;let D=t=>{let i=Fe(e,e.FRAGMENT_SHADER,t),o=e.createProgram();if(!i||!o)return null;if(e.attachShader(o,Y),e.attachShader(o,i),e.bindAttribLocation(o,0,"aPosition"),e.linkProgram(o),e.deleteShader(i),!e.getProgramParameter(o,e.LINK_STATUS))return e.deleteProgram(o),null;let r={},a=e.getProgramParameter(o,e.ACTIVE_UNIFORMS);for(let u=0;u<a;u++){let l=e.getActiveUniform(o,u);l&&(r[l.name]=e.getUniformLocation(o,l.name))}return{program:o,uniforms:r}},p={splat:D(Qe),advect:D(Je),maccormack:D(Ze),divergence:D(et),scale:D(tt),pressure:D(ot),gradient:D(rt),prefilter:D(it),down:D(nt),up:D(at),display:D(ut)};if(Object.values(p).some(t=>!t))return;let K=e.createVertexArray(),ue=e.createBuffer();e.bindVertexArray(K),e.bindBuffer(e.ARRAY_BUFFER,ue),e.bufferData(e.ARRAY_BUFFER,new Float32Array([-1,-1,3,-1,-1,3]),e.STATIC_DRAW),e.enableVertexAttribArray(0),e.vertexAttribPointer(0,2,e.FLOAT,!1,0,0);let j=document.createElement("canvas");j.width=1,j.height=1;let L=j.getContext("2d",{willReadFrequently:!0}),G=window.matchMedia?.("(prefers-reduced-motion: reduce)").matches??!1,n={width:1,height:1,ratio:1,colorKey:"",color:[.37,.55,1],secondary:[.25,.3,1],pointer:{x:0,y:0,inside:!1},emitter:{x:0,y:0,vx:0,vy:0,px:0,py:0,travelled:0},ready:!1,bursts:[],active:-1/0,time:0,allocated:"",targets:null},O=0,B=0,Q=!0,W=!0,ce=(t,i)=>{if(!L||!t)return i;let o=/^[0-9a-f]{3,8}$/i.test(t)?`#${t}`:t;L.clearRect(0,0,1,1),L.fillStyle="#000000",L.fillStyle=o,L.fillRect(0,0,1,1);let[r,a,u]=L.getImageData(0,0,1,1).data;return[r/255,a/255,u/255]},$e=t=>{let i=`${t.color}|${t.secondaryColor}`;if(i!==n.colorKey)if(n.colorKey=i,n.color=ce(t.color,[.37,.55,1]),t.secondaryColor)n.secondary=ce(t.secondaryColor,n.color);else{let[o,r,a]=st(n.color);n.secondary=ft(o+8,Math.min(1,r*1.1+.05),a)}},_=(t,i,o,r,a)=>{let u=e.createTexture();e.bindTexture(e.TEXTURE_2D,u),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MIN_FILTER,a),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MAG_FILTER,a),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_WRAP_S,e.CLAMP_TO_EDGE),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_WRAP_T,e.CLAMP_TO_EDGE),e.texImage2D(e.TEXTURE_2D,0,o,t,i,0,r,e.HALF_FLOAT,null);let l=e.createFramebuffer();return e.bindFramebuffer(e.FRAMEBUFFER,l),e.framebufferTexture2D(e.FRAMEBUFFER,e.COLOR_ATTACHMENT0,e.TEXTURE_2D,u,0),e.viewport(0,0,t,i),e.clearColor(0,0,0,0),e.clear(e.COLOR_BUFFER_BIT),{texture:u,fbo:l,width:t,height:i,texel:[1/t,1/i]}},J=(t,i,o,r,a)=>{let u=_(t,i,o,r,a),l=_(t,i,o,r,a);return{get read(){return u},get write(){return l},swap(){let d=u;u=l,l=d},targets(){return[u,l]}}},Ne=t=>{e.deleteTexture(t.texture),e.deleteFramebuffer(t.fbo)},le=()=>{let t=n.targets;t&&([...t.velocity.targets(),...t.dye.targets(),...t.pressure.targets(),t.divergence,t.forward,t.back,...t.bloom].forEach(Ne),n.targets=null)},We=()=>{let t=n.targets;t&&(e.clearColor(0,0,0,0),[...t.velocity.targets(),...t.dye.targets(),...t.pressure.targets()].forEach(i=>{e.bindFramebuffer(e.FRAMEBUFFER,i.fbo),e.clear(e.COLOR_BUFFER_BIT)}))},se=()=>{let t=I.current,i=`${t.quality}|${n.width}|${n.height}|${g.width}|${g.height}`;if(i===n.allocated&&n.targets)return;le(),n.allocated=i;let o=Ue[t.quality],r=n.width/n.height,a=b=>r>=1?[Math.round(b*r),b]:[b,Math.round(b/r)],[u,l]=a(o.sim),[d,y]=a(o.dye),s=Math.min(1,g.width/d,g.height/y);d=Math.max(2,Math.round(d*s)),y=Math.max(2,Math.round(y*s));let c=[],x=d>>1,A=y>>1;for(let b=0;b<Me;b++)c.push(_(Math.max(1,x),Math.max(1,A),e.RGBA16F,e.RGBA,e.LINEAR)),x>>=1,A>>=1;n.targets={velocity:J(u,l,e.RG16F,e.RG,e.LINEAR),dye:J(d,y,e.RGBA16F,e.RGBA,e.LINEAR),forward:_(d,y,e.RGBA16F,e.RGBA,e.LINEAR),back:_(d,y,e.RGBA16F,e.RGBA,e.LINEAR),pressure:J(u,l,e.R16F,e.RED,e.NEAREST),divergence:_(u,l,e.R16F,e.RED,e.NEAREST),bloom:c}},Z=!1,fe=()=>{let t=I.current,i=Math.max(1,P.clientWidth),o=Math.max(1,P.clientHeight),r=Math.min(window.devicePixelRatio||1,Math.max(.5,t.maxDevicePixelRatio||2)),a=Math.max(1,Math.round(i*r)),u=Math.max(1,Math.round(o*r));(g.width!==a||g.height!==u)&&(g.width=a,g.height=u),n.width=i,n.height=o,n.ratio=r,se()},de=()=>{Z=!0,F()},T=t=>{t?(e.bindFramebuffer(e.FRAMEBUFFER,t.fbo),e.viewport(0,0,t.width,t.height)):(e.bindFramebuffer(e.FRAMEBUFFER,null),e.viewport(0,0,g.width,g.height)),e.drawArrays(e.TRIANGLES,0,3)},w=(t,i)=>(e.useProgram(t.program),t.uniforms.uTexel&&e.uniform2f(t.uniforms.uTexel,i[0],i[1]),t.uniforms),f=(t,i)=>(e.activeTexture(e.TEXTURE0+t),e.bindTexture(e.TEXTURE_2D,i.texture),t),k=(t,i,o,r,a,u,l,d,y,s=u)=>{let c=w(p.splat,t.read.texel);e.uniform1i(c.uTarget,f(0,t.read)),e.uniform1f(c.uAspect,n.width/n.height),e.uniform2f(c.uA,i/n.width,1-o/n.height),e.uniform2f(c.uB,r/n.width,1-a/n.height),e.uniform1f(c.uRadius,u/n.height),e.uniform1f(c.uWide,s/n.height),e.uniform3f(c.uValue,l[0],l[1],l[2]),e.uniform1f(c.uMode,d),e.uniform1f(c.uStrength,y),T(t.write),t.swap()},me=(t,i)=>{let{velocity:o}=n.targets;return[t*o.read.width/n.width,-i*o.read.height/n.height]},ve=t=>Math.max(t.trailWidth*.5,n.height/n.targets.dye.read.height*.9),Xe=(t,i,o)=>{let{emitter:r,pointer:a}=n,{velocity:u,dye:l}=n.targets;if(r.px=r.x,r.py=r.y,G||t.followSpeed>=1)r.x=a.x,r.y=a.y;else{let x=10+t.followSpeed*50,A=Math.max(1,Math.ceil(i/.004)),b=i/A;for(let $=0;$<A;$++)r.vx+=(x*x*(a.x-r.x)-2*x*r.vx)*b,r.vy+=(x*x*(a.y-r.y)-2*x*r.vy)*b,r.x+=r.vx*b,r.y+=r.vy*b}let d=r.x-r.px,y=r.y-r.py;if(Math.hypot(d,y)<.05||!t.enabled)return;let c=ve(t);if(!G){let x=me(d/Math.max(i,.001),y/Math.max(i,.001));k(u,r.px,r.py,r.x,r.y,c*4+18,[x[0],x[1],0],3,lt*.6)}k(l,r.px,r.py,r.x,r.y,c,[5.6,5.6,.7],2,1,c*5+6),n.active=o},He=(t,i,o,r)=>{let{velocity:a,dye:u}=n.targets,l=ve(t),d=6,y=Math.random()*Math.PI*2;for(let s=0;s<d;s++){let c=y+s/d*Math.PI*2+(Math.random()-.5)*.5,x=Math.cos(c),A=Math.sin(c),b=20+Math.random()*14,$=i+x*3,we=o+A*3,Se=i+x*b,De=o+A*b;if(!G){let Ae=me(Math.cos(c+.6)*760,Math.sin(c+.6)*760);k(a,$,we,Se,De,18,[Ae[0],Ae[1],0],1,.9)}k(u,$,we,Se,De,l*1.1,[2.4,2.4,.3],0,1,l*5+6)}k(u,i,o,i+.01,o,l*2.2,[1.8,1.8,.4],0,1,l*7+10),n.active=r},ze=(t,i)=>{let{velocity:o,dye:r,pressure:a,divergence:u}=n.targets;if(!G){let c=w(p.divergence,o.read.texel);e.uniform1i(c.uVelocity,f(0,o.read)),T(u),c=w(p.scale,a.read.texel),e.uniform1i(c.uSource,f(0,a.read)),e.uniform1f(c.uValue,.8),T(a.write),a.swap(),c=w(p.pressure,a.read.texel),e.uniform1i(c.uDivergence,f(1,u));for(let A=0;A<ct;A++)e.uniform1i(c.uPressure,f(0,a.read)),T(a.write),a.swap();c=w(p.gradient,o.read.texel),e.uniform1i(c.uPressure,f(0,a.read)),e.uniform1i(c.uVelocity,f(1,o.read)),T(o.write),o.swap(),c=w(p.advect,o.read.texel),e.uniform2f(c.uVelocityTexel,o.read.texel[0],o.read.texel[1]),e.uniform1i(c.uVelocity,f(0,o.read)),e.uniform1i(c.uSource,f(0,o.read)),e.uniform1f(c.uDt,i);let x=Math.exp(-i*1.2);e.uniform4f(c.uDecay,x,x,1,1),T(o.write),o.swap()}let l=[Math.exp(-i*4.6/(t.linger*.8)),Math.exp(-i*4.6/(t.linger*.2)),Math.exp(-i*4.6/(t.linger*1.2)),1],{forward:d,back:y}=n.targets;if(G){let c=w(p.advect,r.read.texel);e.uniform2f(c.uVelocityTexel,o.read.texel[0],o.read.texel[1]),e.uniform1i(c.uVelocity,f(0,o.read)),e.uniform1i(c.uSource,f(1,r.read)),e.uniform1f(c.uDt,0),e.uniform4f(c.uDecay,l[0],l[1],l[2],l[3]),T(r.write),r.swap();return}let s=w(p.advect,r.read.texel);e.uniform2f(s.uVelocityTexel,o.read.texel[0],o.read.texel[1]),e.uniform1i(s.uVelocity,f(0,o.read)),e.uniform1i(s.uSource,f(1,r.read)),e.uniform1f(s.uDt,i),e.uniform4f(s.uDecay,1,1,1,1),T(d),e.uniform1i(s.uSource,f(1,d)),e.uniform1f(s.uDt,-i),T(y),s=w(p.maccormack,r.read.texel),e.uniform2f(s.uVelocityTexel,o.read.texel[0],o.read.texel[1]),e.uniform2f(s.uSourceTexel,r.read.texel[0],r.read.texel[1]),e.uniform1i(s.uVelocity,f(0,o.read)),e.uniform1i(s.uSource,f(1,r.read)),e.uniform1i(s.uForward,f(2,d)),e.uniform1i(s.uBack,f(3,y)),e.uniform1f(s.uDt,i),e.uniform4f(s.uDecay,l[0],l[1],l[2],l[3]),T(r.write),r.swap()},xe=(t,i)=>{e.uniform3f(t.uColor,n.color[0],n.color[1],n.color[2]),e.uniform3f(t.uSecondary,n.secondary[0],n.secondary[1],n.secondary[2]),e.uniform1f(t.uIntensity,i.intensity),e.uniform1f(t.uHotspot,i.hotspot)},qe=t=>{let{dye:i,bloom:o}=n.targets;if(t.glow>0){let a=w(p.prefilter,o[0].texel);e.uniform1i(a.uDye,f(0,i.read)),e.uniform2f(a.uDyeTexel,i.read.texel[0],i.read.texel[1]),xe(a,t),T(o[0]),a=w(p.down,o[0].texel);for(let u=1;u<o.length;u++)e.uniform1i(a.uSource,f(0,o[u-1])),e.uniform2f(a.uSourceTexel,o[u-1].texel[0],o[u-1].texel[1]),T(o[u]);e.enable(e.BLEND),e.blendFunc(e.ONE,e.ONE),a=w(p.up,o[0].texel);for(let u=o.length-1;u>0;u--)e.uniform1i(a.uSource,f(0,o[u])),e.uniform2f(a.uSourceTexel,o[u].texel[0],o[u].texel[1]),T(o[u-1]);e.disable(e.BLEND)}let r=w(p.display,[1/g.width,1/g.height]);e.uniform1i(r.uDye,f(0,i.read)),e.uniform1i(r.uBloom,f(1,o[0])),xe(r,t),e.uniform1f(r.uGlow,t.glow>0?t.glow*1.4/Me:0),e.uniform1f(r.uGrain,t.grain),e.uniform1f(r.uTime,n.time),e.uniform1f(r.uLight,t.theme==="light"?1:0),T(null)},he=()=>{e.bindFramebuffer(e.FRAMEBUFFER,null),e.viewport(0,0,g.width,g.height),e.clearColor(0,0,0,0),e.clear(e.COLOR_BUFFER_BIT)},ye=t=>{if(O=0,Z&&(Z=!1,fe()),!Q||!W||document.hidden)return;let i=I.current,o=B?Math.min(1/30,(t-B)/1e3):1/60;B=t,n.time+=o;let r=Math.min(window.devicePixelRatio||1,Math.max(.5,i.maxDevicePixelRatio||2));for(Math.abs(r-n.ratio)>.01&&fe(),se(),$e(i),e.bindVertexArray(K),e.disable(e.BLEND),n.ready&&Xe(i,o,t);n.bursts.length;){let[l,d]=n.bursts.shift();He(i,l,d,t)}ze(i,o),qe(i);let a=t-n.active>i.linger*1200+900,u=Math.hypot(n.emitter.vx,n.emitter.vy)<1;if(a&&u){We(),he(),B=0;return}O=requestAnimationFrame(ye)},F=()=>{!O&&Q&&W&&!document.hidden&&(O=requestAnimationFrame(ye))},ge=t=>{let i=P.getBoundingClientRect(),o=t.clientX-i.left,r=t.clientY-i.top;if(!(o>=0&&r>=0&&o<=i.width&&r<=i.height)){n.pointer.inside&&(n.pointer.inside=!1,n.ready=!1,F());return}n.ready||(n.emitter.x=o,n.emitter.y=r,n.emitter.px=o,n.emitter.py=r,n.emitter.vx=0,n.emitter.vy=0,n.ready=!0),n.pointer.x=o,n.pointer.y=r,n.pointer.inside=!0,F()},pe=t=>{let i=I.current;if(!i.clickBurst||!i.enabled)return;let o=P.getBoundingClientRect(),r=t.clientX-o.left,a=t.clientY-o.top;r<0||a<0||r>o.width||a>o.height||(n.bursts.push([r,a]),F())},be=()=>{n.pointer.inside=!1,n.ready=!1,F()},Re=()=>{B=0,F()},Te=new ResizeObserver(()=>{de(),F()});Te.observe(P);let Ee=new IntersectionObserver(t=>{W=t.some(i=>i.isIntersecting),W&&(B=0,F())});return Ee.observe(P),window.addEventListener("pointermove",ge,{passive:!0}),window.addEventListener("pointerdown",pe,{passive:!0}),document.documentElement.addEventListener("pointerleave",be),document.addEventListener("visibilitychange",Re),de(),he(),()=>{Q=!1,cancelAnimationFrame(O),Te.disconnect(),Ee.disconnect(),window.removeEventListener("pointermove",ge),window.removeEventListener("pointerdown",pe),document.documentElement.removeEventListener("pointerleave",be),document.removeEventListener("visibilitychange",Re),le(),Object.values(p).forEach(t=>e.deleteProgram(t.program)),e.deleteShader(Y),e.deleteBuffer(ue),e.deleteVertexArray(K)}},[]);let ke=Ce??(oe==="light"?"normal":"screen");return(0,N.jsxs)("div",{ref:ne,className:`glow-cursor${ie?` ${ie}`:""}`,style:Ge,...Oe,children:[(0,N.jsx)("canvas",{ref:ae,className:"glow-cursor__canvas",style:{mixBlendMode:ke},"aria-hidden":"true"}),re&&(0,N.jsx)("div",{className:"glow-cursor__content",children:re})]})},Le=dt;var _e=C(X());function gt(v){let h=(0,Be.createRoot)(v);return h.render((0,_e.jsx)(Le,{color:"#5f8bff",intensity:1.3,trailWidth:3,linger:1.4,glow:1.2,clickBurst:!0,theme:"dark"})),()=>h.unmount()}export{gt as mountGuildGlow};
