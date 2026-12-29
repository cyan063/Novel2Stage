shader_type canvas_item;
render_mode unshaded;

uniform sampler2D screen : hint_screen_texture, repeat_disable, filter_linear_mipmap;
uniform int mode;
uniform float phase;
uniform float strength;

float noise_at(vec2 p) {
	vec3 q = fract(vec3(p.xyx) * vec3(.1031, .1030, .0973));
	q += dot(q, q.yzx + 33.33);
	return fract((q.x + q.y) * q.z);
}

float noise_field(vec2 p) {
	vec2 i = floor(p);
	vec2 f = smoothstep(vec2(0.), vec2(1.), fract(p));
	return mix(mix(noise_at(i), noise_at(i+vec2(1.,0.)), f.x),
		mix(noise_at(i+vec2(0.,1.)), noise_at(i+1.), f.x), f.y);
}

vec3 sample_at(vec2 p) {
	return textureLod(screen, p, 0.).rgb;
}

void fragment() {
	vec2 uv = SCREEN_UV;
	vec2 d = uv - .5;
	vec2 p = d * vec2(SCREEN_PIXEL_SIZE.y / SCREEN_PIXEL_SIZE.x, 1.);
	float r = length(p);
	float t = phase;
	float k = sin(3.14159265*t);
	float edge = smoothstep(.1, .8, r);
	float fade = smoothstep(0., .12, t) * (1. - smoothstep(.7, 1., t));
	vec3 base = sample_at(uv);
	vec3 c = base;
	float a = fade;
	if (mode == 0) { // heartbeat
		float pulse = pow(.5 + .5*cos(31.4*(t-.18)), 6.) * (1.-smoothstep(.18,.6,t));
		c = sample_at(uv-d*.018*pulse) * (1.-.18*edge*pulse);
	} else if (mode == 1) { // pressure
		c *= 1. - smoothstep(.09, .72, abs(d.x)+abs(d.y)*.72+.2*k);
		c *= vec3(.6,.65,.85);
		a = k;
	} else if (mode == 2) { // dizzy
		float angle = .13*k*sin(t*15.);
		vec2 q = mat2(vec2(cos(angle), sin(angle)), vec2(-sin(angle), cos(angle))) * d;
		c = textureLod(screen, .5+q*.85, 2.7*k).rgb;
		c = mix(c, sample_at(uv+d*.08*k), .35);
	} else if (mode == 3) { // memory
		vec3 soft = textureLod(screen, uv, 3.).rgb;
		float l = dot(mix(base,soft,.5), vec3(.3,.59,.11));
		c = vec3(1.,.79,.55)*l + vec3(.19,.16,.12) + .33*edge;
		c += (noise_at(floor(FRAGCOORD.xy*.5)+floor(t*18.))-.5)*.055;
	} else if (mode == 4) { // gloom
		float y = smoothstep(.17,.38,uv.y+.1*noise_field(vec2(p.x*95.,.3))-k*.45);
		c = mix(vec3(.025,.03,.07), base*.75, y);
	} else if (mode == 5) { // defocus
		c = textureLod(screen, uv, 4.8*k).rgb;
	} else if (mode == 6) { // blackout
		c = vec3(0.);
		a = smoothstep(0.,.82,k);
	} else if (mode == 7) { // ink_bloom
		float ink = r + .27*noise_field(p*7.) + .085*noise_field(p*42.) + .034*noise_field(p*143.);
		c = vec3(.017,.027,.047) + .075*noise_field(p*18.);
		a = 1.-smoothstep(1.63*k-.17,1.63*k,ink);
	} else if (mode == 8) { // shatter
		float sector = atan(p.y,p.x)*2.8;
		float n = noise_at(vec2(floor(sector),.5));
		float ring = r*(4.+n*4.) + fract(sector)*.57;
		float shard = noise_at(vec2(floor(sector),floor(ring)));
		vec2 offset = vec2(d.x*shard,d.y*n+shard*t)*t*.22;
		c = sample_at(uv-offset)*(.75+shard*.5);
		c += (1.-smoothstep(.0,.017,min(fract(sector),fract(ring))))*.8;
	} else if (mode == 9) { // iris
		c = vec3(.008,.012,.02);
		a = smoothstep(1.8*(1.-k)-.06,1.8*(1.-k),r);
	} else if (mode == 10) { // letterbox
		c = vec3(0.);
		a = smoothstep(.493-.125*fade,.5-.125*fade,abs(d.y));
	} else if (mode == 11) { // shutter
		float strip = fract(uv.y*11.);
		c = vec3(.04,.056,.09)*strip;
		a = smoothstep(1.-k,1.01-k,strip);
	} else if (mode == 12) { // page_turn
		float x = uv.x+.24*d.y;
		float fold = 1.13-t*1.52;
		float dist = x-fold;
		c = mix(base * (.98-.65*exp(-abs(dist)*12.)),vec3(1.,.947,.83)*(.85+.15*cos(dist*17.)),step(0.,dist));
		a *= 1.-smoothstep(.16,.165,dist);
	} else if (mode == 13) { // speed_zoom
		for (int j=1; j<10; j++) {
			c += sample_at(uv-d*(float(j)*.031*k));
		}
		c *= .1;
		c += smoothstep(.88,1.,noise_at(vec2(floor(atan(p.y,p.x)*92.),.7))) * edge * k;
	} else if (mode == 14) { // camera_flash
		float close = smoothstep(.5,.82,t)*(1.-smoothstep(.82,1.,t));
		c = mix(vec3(1.,.98,.91), base, smoothstep(.16,.55,t));
		c *= 1.-smoothstep(.49-close*.5,.51-close*.5,abs(d.y));
		a = smoothstep(0.,.14,t);
	} else if (mode == 15) { // soft_light
		vec3 blur = textureLod(screen, uv, 4.5).rgb;
		c = mix(base, blur, .3) + blur*.4 + vec3(1.,.72,.68)*(.06+.4*edge);
		a = k;
	} else if (mode == 16) { // comic
		float dots = length(fract((p+vec2(0.,t*.04))*57.)-.5);
		c = mix(base, vec3(1.), .22);
		a *= smoothstep(.42,.83,r) * (1.-smoothstep(.16,.24,dots));
	} else if (mode == 17) { // distort
		c = sample_at(uv+d*sin(36.*r-14.*t)*.085*k);
	} else if (mode == 18) { // flicker
		float f = smoothstep(.22,.24,t)-smoothstep(.27,.3,t)+smoothstep(.52,.58,t)-smoothstep(.68,.7,t);
		c *= .15 + f*.65 + (1.-edge)*.18;
	} else if (mode == 19) { // tunnel
		c = vec3(.02,0.,.02);
		a = smoothstep(.67-.63*k,1.2-.95*k,r);
	} else if (mode == 20) { // static_noise
		c = vec3(noise_at(floor(FRAGCOORD.xy*.4)+floor(t*23.)))*.77;
		c *= .8+.2*sin(uv.y*630.);
		a *= .76;
	} else if (mode == 21) { // haunt
		c = mix(sample_at(uv+vec2(k*.084,0.)),sample_at(uv-vec2(k*.057,.015)),.44);
		c *= vec3(.49,.85,.91);
		c += .23*base;
	} else if (mode == 22) { // glitch
		float n = noise_at(vec2(floor(uv.y*32.),floor(t*12.)));
		vec2 off = vec2(step(.74,n)*(.86-n)*.82,0.);
		c = sample_at(uv+off);
		c.r = sample_at(uv+off+vec2(.012,0.)).r;
		c.b = sample_at(uv+off-vec2(.017,0.)).b;
	} else if (mode == 23) { // scan
		float band = uv.y-1.28*t+.14;
		c = vec3(.1,.92,.85) * (.74+.26*sin(p.y*720.))*(.22+dot(base,vec3(.33)));
		c += vec3(.36,1.,.84)*exp(-abs(band)*65.);
		a *= 1.-smoothstep(0.,.06,band);
	}
	COLOR = vec4(mix(base, c, clamp(a*strength,0.,1.)), 1.);
}
