// One wave field, written twice from the same numbers: the shader draws it and the board stands on
// it. The idea (sample the wave on the CPU, mirror it in GLSL) comes from christianpasinrey/drift (MIT).
export const SETS = 5, SPAN = 155, FAR = 178, SPEED = 6.4;
const smooth = (a, b, v) => { const t = Math.min(1, Math.max(0, (v - a) / (b - a))); return t * t * (3 - 2 * t); };

export const crestZ = (k, t) => FAR - ((t * SPEED + (k * SPAN) / SETS) % SPAN);
export const crestHeight = (k, x, zc) => 3.1 * smooth(FAR, 118, zc) * smooth(44, 64, zc)
  * (0.68 + 0.32 * Math.sin(x * 0.035 + k * 2.1)) * (1 - 0.92 * Math.exp(-(((x - 78) / 32) ** 2)));

export function waveAt(x, z, t) {
  let y = 0.16 * Math.sin(x * 0.19 + t * 1.1) + 0.13 * Math.sin(z * 0.23 - t * 1.4) + 0.07 * Math.sin((x + z) * 0.41 + t * 1.9);
  let crest = -1, near = 0;
  for (let k = 0; k < SETS; k++) {
    const zc = crestZ(k, t), dz = z - zc, w = dz < 0 ? 2 : 6.5;
    const h = crestHeight(k, x, zc) * Math.exp(-(dz * dz) / (2 * w * w));
    y += h;
    if (h > near) { near = h; crest = k; }
  }
  return { y, crest, swell: near };
}

export const waveGLSL = `
float swells(vec2 p,float t,out float foam){
  float y=.16*sin(p.x*.19+t*1.1)+.13*sin(p.y*.23-t*1.4)+.07*sin((p.x+p.y)*.41+t*1.9);
  foam=0.;
  for(int i=0;i<${SETS};i++){
    float k=float(i),zc=${FAR.toFixed(1)}-mod(t*${SPEED.toFixed(2)}+k*${(SPAN / SETS).toFixed(4)},${SPAN.toFixed(1)});
    float a=3.1*smoothstep(118.,${FAR.toFixed(1)},zc);
    a=(3.1-a)*smoothstep(44.,64.,zc)*(.68+.32*sin(p.x*.035+k*2.1))*(1.-.92*exp(-pow((p.x-78.)/32.,2.)));
    float dz=p.y-zc,w=dz<0.?2.:6.5,h=a*exp(-dz*dz/(2.*w*w));
    y+=h;
    float broken=1.-smoothstep(72.,104.,zc+9.*sin(p.x*.06+k));
    foam=max(foam,broken*smoothstep(.3,1.1,h)*(dz<1.?1.:exp(-(dz-1.)*.16)));
    foam=max(foam,.75*smoothstep(1.9,2.7,h)*step(dz,1.2));
  }
  return y;
}`;
