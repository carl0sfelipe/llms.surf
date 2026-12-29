// The coast. ground(x, z) is the only truth about height: the terrain mesh, the water's shallows,
// the walking feet and the swimming limit all read it.
const smooth = (a, b, v) => { const t = Math.min(1, Math.max(0, (v - a) / (b - a))); return t * t * (3 - 2 * t); };
export const ISLAND = { x: 78, z: 112, r: 21 };
export const HEAD = { x: -84, z: 68, r: 14 };
export const BRIDGE = { x: 78, from: 40, to: 103, half: 1.9, y: 2.1 };
export const shoreZ = (x) => 51 + 6 * Math.sin(x * 0.028 + 0.6) + 2.5 * Math.sin(x * 0.07);
const profile = (inside) => (inside < 0 ? Math.max(-9, inside * 0.24) : 1.5 * smooth(0, 15, inside));
const mound = (c, x, z) => {
  const a = Math.atan2(z - c.z, x - c.x);
  return c.r + 1.8 * Math.sin(a * 3 + 1) + 1.1 * Math.sin(a * 5) - Math.hypot(x - c.x, z - c.z);
};
export function ground(x, z) {
  const inside = Math.min(shoreZ(x) - z, 109 + 3 * Math.sin(z * 0.06) - x, x + 122 + 5 * Math.sin(z * 0.05));
  let y = profile(inside);
  if (inside > 0) {
    const north = smooth(-60, -128, z), west = smooth(-96, -118, x) * smooth(48, 10, z);
    const peaks = 19 + 13 * Math.sin(x * 0.045 + 1) + 9 * Math.sin(x * 0.11 + z * 0.05) + 6 * Math.sin(z * 0.16 + x * 0.02) + 3 * Math.sin(x * 0.31) * Math.sin(z * 0.27);
    y += north * smooth(0, 34, inside) * Math.max(4, peaks) + west * 5 * smooth(0, 14, inside);
  }
  return Math.max(y, profile(mound(ISLAND, x, z)), profile(mound(HEAD, x, z)) * 1.5);
}
export const onBridge = (x, z) => Math.abs(x - BRIDGE.x) < BRIDGE.half && z > BRIDGE.from && z < BRIDGE.to;
export function deck(x, z) {
  const y = ground(x, z);
  if (!onBridge(x, z)) return y;
  return Math.max(y, 1.5 + (BRIDGE.y - 1.5) * smooth(BRIDGE.from, BRIDGE.from + 6, z) * smooth(BRIDGE.to, BRIDGE.to - 6, z));
}

export function makeLand(THREE, scene, sunDir, waveGLSL, lite) {
  const sx = lite ? 130 : 230, sz = lite ? 130 : 230;
  const geo = new THREE.PlaneGeometry(330, 300, sx, sz);
  geo.rotateX(-Math.PI / 2);
  geo.translate(0, 0, -2);
  const p = geo.attributes.position, color = new Float32Array(p.count * 3), c = new THREE.Color();
  const sand = new THREE.Color(0xf3d9a4), wet = new THREE.Color(0xc9a56f), grass = new THREE.Color(0x7fb069), dark = new THREE.Color(0x3f7d55), rock = new THREE.Color(0x8b7862);
  for (let i = 0; i < p.count; i++) {
    const x = p.getX(i), z = p.getZ(i), y = ground(x, z);
    p.setY(i, y);
    const mottled = 0.5 + 0.5 * Math.sin(x * 0.7 + Math.sin(z * 0.5) * 2) * Math.sin(z * 0.63 + x * 0.2);
    if (y < 0.25) c.copy(wet).lerp(sand, smooth(-0.7, 0.25, y));
    else c.copy(sand).lerp(grass, smooth(1.36, 1.5, y));
    if (y > 2.2) c.lerp(dark, smooth(2.2, 9, y) * (0.55 + 0.45 * mottled)).lerp(rock, smooth(20, 34, y) * mottled);
    c.offsetHSL(0, 0, (mottled - 0.5) * 0.025);
    c.toArray(color, i * 3);
  }
  geo.setAttribute('color', new THREE.BufferAttribute(color, 3));
  geo.computeVertexNormals();
  const land = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 1 }));
  land.receiveShadow = true;
  scene.add(land);

  const skyGLSL = `
  uniform vec3 sun;
  vec3 sky(vec3 d){
    float h=max(0.,d.y),toward=clamp(.5+.5*dot(normalize(d.xz+1e-4),normalize(sun.xz)),0.,1.);
    vec3 low=mix(vec3(.72,.88,.93),vec3(1.,.76,.46),pow(toward,1.6));
    vec3 c=mix(low,vec3(.33,.68,.82),smoothstep(.0,.3,h));
    c=mix(c,vec3(.06,.28,.48),smoothstep(.2,.95,h));
    float a=max(dot(normalize(sun),d),0.);
    return c+vec3(1.,.72,.38)*(.3*pow(a,22.)+.9*pow(a,240.)+3.*smoothstep(.9991,.9995,a));
  }`;
  const uniforms = { time: { value: 0 }, sun: { value: sunDir } };
  const dome = new THREE.Mesh(new THREE.SphereGeometry(720, 32, 18), new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, uniforms,
    vertexShader: 'varying vec3 d;void main(){d=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
    fragmentShader: `${skyGLSL}
    varying vec3 d;
    float puff(vec2 p){return sin(p.x)*sin(p.y*1.3)+.5*sin(p.x*2.3+1.)*sin(p.y*2.9)+.28*sin(p.x*5.1)*sin(p.y*6.3+2.);}
    void main(){vec3 n=normalize(d);vec3 c=sky(n);
      vec2 q=n.xz/(n.y+.16)*2.1;float cloud=smoothstep(.42,1.25,puff(q)+.35*puff(q*2.7))*smoothstep(.02,.2,n.y);
      c=mix(c,mix(vec3(1.,.95,.88),vec3(1.,.84,.66),.5+.5*dot(normalize(n.xz),normalize(sun.xz))),cloud*.62);
      gl_FragColor=vec4(c,1.);
      #include <colorspace_fragment>
    }`,
  }));
  dome.renderOrder = -2;
  scene.add(dome);

  const wx = lite ? 90 : 190, wz = lite ? 150 : 330;
  const sea = new THREE.PlaneGeometry(1, 1, wx, wz);
  const w = sea.attributes.position, bed = new Float32Array(w.count);
  for (let i = 0; i < w.count; i++) {
    // Dense where the waves break, sparse toward the horizon.
    const u = w.getX(i) * 2, v = 0.5 - w.getY(i);
    const x = 125 * u + 395 * u ** 5;
    const z = v < 0.12 ? 32 - (0.12 - v) * 2100 : v < 0.86 ? 32 + ((v - 0.12) / 0.74) * 152 : 184 + ((v - 0.86) / 0.14) ** 2 * 460;
    w.setXYZ(i, x, 0, z);
    bed[i] = ground(x, z);
  }
  sea.setAttribute('bed', new THREE.BufferAttribute(bed, 1));
  const water = new THREE.Mesh(sea, new THREE.ShaderMaterial({
    side: THREE.DoubleSide, uniforms,
    vertexShader: `attribute float bed;uniform float time;varying vec3 at;varying float deep;${waveGLSL}
      void main(){vec3 q=position;float f;deep=bed;q.y=swells(q.xz,time,f)*smoothstep(.1,-1.6,bed);at=q;gl_Position=projectionMatrix*viewMatrix*vec4(q,1.);}`,
    fragmentShader: `${skyGLSL}uniform float time;varying vec3 at;varying float deep;${waveGLSL}
      void main(){
        float foam,f;vec2 p=at.xz;float calm=smoothstep(.1,-1.6,deep);
        float y=swells(p,time,foam),dx=swells(p+vec2(.35,0.),time,f)-y,dz=swells(p+vec2(0.,.35),time,f)-y;
        vec3 v=cameraPosition-at;float far=length(v);v/=far;
        vec2 q=p+.3*sin(p.yx*1.3+time*.6);
        vec2 r=sin(q*vec2(1.3,3.7)+q.yx+time)+.5*sin(q.yx*vec2(6.1,8.3)-q*3.-time*1.5);
        vec3 n=normalize(vec3(-dx/.35*calm,1.,-dz/.35*calm)+vec3(r.x,0.,r.y)*.045*exp(-far*.006));
        float fres=.03+.75*pow(clamp(1.-dot(n,v),0.,1.),4.);
        float depth=smoothstep(0.,-7.5,deep);
        vec3 body=mix(vec3(.21,.78,.72),vec3(.012,.2,.31),depth);
        body+=vec3(.05,.42,.38)*smoothstep(.5,2.9,y)*calm;
        body*=.82+.3*dot(n,normalize(sun));
        vec3 rf=reflect(-v,n);rf.y=abs(rf.y);
        vec3 c=mix(body,sky(rf),fres);
        c+=vec3(1.,.83,.5)*pow(max(dot(rf,normalize(sun)),0.),160.)*.9;
        float lace=.5+.5*sin(p.x*2.1+r.y*1.7)*sin(p.y*2.7+r.x*1.6);
        float edge=.5+.5*sin(time*.55+p.x*.05);
        float wash=smoothstep(-.85-.55*edge,-.12,deep)*(.55+.45*lace);
        c=mix(c,vec3(.96,.99,1.),clamp(smoothstep(.25,.85,foam*calm*(.72+.5*lace))+wash*.85,0.,1.));
        c=mix(c,sky(normalize(vec3(-v.x,.015,-v.z))),smoothstep(230.,620.,far));
        gl_FragColor=vec4(c,1.);
        #include <colorspace_fragment>
      }`,
  }));
  water.frustumCulled = false;
  scene.add(water);
  return { land, tick(t) { uniforms.time.value = t; } };
}
