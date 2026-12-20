// Shared atmospheric radiance keeps the horizon and its reflection continuous.
const atmosphere = `
const vec3 sunDir = normalize(vec3(-.51,.155,-1.));
vec3 sky(vec3 d) {
  float h = max(0.,d.y);
  float a = max(dot(sunDir,d),0.);
  vec3 air = mix(vec3(1.,.77,.53),vec3(.23,.67,.87),smoothstep(0.,.34,h));
  air = mix(air,vec3(.035,.22,.5),smoothstep(.24,.94,h));
  return air + vec3(1.,.65,.3)*(.42*pow(a,35.)+1.8*pow(a,900.)+3.*smoothstep(.99966,.9998,a));
}`;

export function makeSea(THREE, scene, geometry, heightAt) {
  const spray = new THREE.BufferAttribute(new Float32Array(geometry.attributes.position.count),1);
  geometry.setAttribute('spray',spray);
  const time = {value:0}, wind = {value:1}, submerged = {value:false};
  const host = {value:new THREE.Vector4()}, rival = {value:new THREE.Vector4()};
  const vertex = `
    varying vec3 point;
    void main(){
      point = position;
      gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
    }`;
  const dome = new THREE.Mesh(new THREE.SphereGeometry(410,32,16),new THREE.ShaderMaterial({
    side:THREE.BackSide, depthWrite:false,
    vertexShader:vertex,
    fragmentShader:atmosphere+`
    varying vec3 point;
    void main(){gl_FragColor=vec4(sky(normalize(point-cameraPosition)),1.);}`
  }));
  dome.renderOrder = -1;
  scene.add(dome);
  const water = new THREE.Mesh(geometry,new THREE.ShaderMaterial({
    side:THREE.DoubleSide, uniforms:{ time,wind,submerged,host,rival },
    vertexShader:`
      attribute float spray;
      varying float white;
      varying vec3 point, slope;
      void main(){
        white = spray;
        slope = normal;
        point = position;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
      }`,
    fragmentShader: atmosphere+`
      uniform float time, wind;
      uniform bool submerged;
      uniform vec4 host,rival;
      varying float white;
      varying vec3 point, slope;
      float wake(vec4 board, vec2 p){
        float speed=length(board.zw);
        vec2 forward=board.zw/max(.01,speed);
        vec2 v=board.xy-p;
        float back=dot(v,forward);
        float side=abs(dot(v,vec2(forward.y,-forward.x)));
        float width=.38+.07*back;
        float edge=abs(side-.32*back);
        return smoothstep(.1,3.,speed)*step(0.,back)*(1.-smoothstep(.1,width,edge))
          *(1.-smoothstep(0.,2.+speed,back));
      }
      void main(){
        vec3 v=cameraPosition-point;
        float dist=length(v);
        v/=dist;
        vec2 p=point.xz;
        float t=time*wind;
        vec2 q=p+.26*sin(p.yx*1.8+t*.61)+.13*sin(p*3.4+p.yx*2.1-t*.48);
        vec2 ripple=sin(q*vec2(1.5,4.8)+q.yx*1.2+t)
          +.55*sin(q.yx*vec2(7.3,11.)-q*4.2-t*1.6)
          +.24*sin(q*19.+q.yx*9.+t*3.);
        vec3 n=normalize(slope+vec3(ripple.x,0.,ripple.y)*(.028*wind));
        vec3 r=reflect(-v,n);
        float fresnel=.04+.88*pow(1.-clamp(dot(n,v),0.,1.),4.);
        float depth=smoothstep(-92.,36.,p.y+point.y*9.);
        vec3 body=mix(vec3(.012,.105,.24),vec3(.012,.73,.69),depth);
        body*=.72+.45*dot(n,sunDir)+.08*point.y;
        float glint=max(0.,dot(r,sunDir));
        vec3 c=mix(body,sky(r),fresnel)+vec3(1.,.8,.49)*(.35*pow(glint,85.)+2.*pow(glint,820.));
        float lace=sin(p.x*5.+ripple.y*3.)*sin(p.y*7.+ripple.x*2.);
        float bubbles=max(white,max(wake(host,p),wake(rival,p)));
        c=mix(c,vec3(.94,.99,1.),smoothstep(.19,.82,bubbles+.19*lace));
        c=mix(c,sky(normalize(vec3(-v.x,0.,-v.z))),smoothstep(58.,128.,dist));
        if(submerged){
          vec3 ray=refract(-v,-n,1.333);
          vec3 light=length(ray)>.01 ? sky(ray) : vec3(.03,.56,.62)*(.7+.24*lace+.24*ripple.y);
          c=mix(vec3(.005,.19,.24),light,.78*exp(-dist*.08));
        }
        gl_FragColor=vec4(c,1.);
      }`
  }));
  scene.add(water);
  const positions=geometry.attributes.position;
  const normals=geometry.attributes.normal;
  const columns=geometry.parameters.widthSegments+1;
  const rows=geometry.parameters.heightSegments+1;
  // Central differences on the regular grid avoid temporary vectors in computeVertexNormals.
  function updateNormals() {
    for(let i=0;i<positions.count;i++){
      const left=i%columns===0 ? i : i-1;
      const right=(i+1)%columns===0 ? i : i+1;
      const back=i<columns ? i : i-columns;
      const front=i>=columns*(rows-1) ? i : i+columns;
      const x=(positions.getY(left)-positions.getY(right))/(positions.getX(right)-positions.getX(left));
      const z=(positions.getY(back)-positions.getY(front))/(positions.getZ(front)-positions.getZ(back));
      const scale=1/Math.sqrt(1+x*x+z*z);
      normals.setXYZ(i,x*scale,scale,z*scale);
    }
    normals.needsUpdate=true;
  }
  let previous=0;
  function track(target,s) {
    target.set(s.x,s.z,s.vx,s.riding ? 6 : s.vz);
  }
  return function updateOcean(t, factor, player, bot, underwater) {
    const fade=Math.exp(-2.2*(t-previous));
    previous=t;
    time.value=t;
    wind.value=factor;
    submerged.value=underwater;
    track(host.value,player);
    track(rival.value,bot);
    for(let i=0;i<positions.count;i++){
      const h=heightAt(positions.getX(i),positions.getZ(i),t);
      positions.setY(i,h);
      spray.array[i]=Math.max(spray.array[i]*fade,Math.min(1,(h-1.1)*1.65));
    }
    spray.needsUpdate=positions.needsUpdate=true;
    updateNormals();
  };
}
