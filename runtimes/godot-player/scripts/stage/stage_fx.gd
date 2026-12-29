extends Node2D
## 在高 900 的舞台坐标中绘制，按实际视口等比缩放。

const FILTER = preload("res://shaders/stage_fx.gdshader")
const FILTERS = [
	"heartbeat", "pressure", "dizzy", "memory", "gloom", "defocus", "blackout", "ink_bloom",
	"shatter", "iris", "letterbox", "shutter", "page_turn", "speed_zoom", "camera_flash",
	"soft_light", "comic", "distort", "flicker", "tunnel", "static_noise", "haunt", "glitch", "scan"
]
const GOLD := Color("ffbf54")
const ICE := Color("78e8ff")
const ROSE := Color("ff86a3")
const VIOLET := Color("b482ff")
const JADE := Color("63ffc9")
const WHITE := Color.WHITE
static var _halo: GradientTexture2D
var effect: String
var duration: float
var strength: float
var elapsed := 0.0
var t := 0.0
var field: Vector2
var origin: Vector2
var _viewport: Control
var _params: Dictionary
var _soft: bool


func _init(id: String, params: Dictionary, viewport: Control, reduced: bool) -> void:
	effect = id
	_params = params
	_viewport = viewport
	var spec: Dictionary = EffectManager.CATALOG[id]
	var timing: Dictionary = spec.params.duration
	if params.has("duration") or spec.kind == "instant":
		duration = clampf(float(params.get("duration", timing.get("default", 1.))), timing.min, timing.max)
	if id in FILTERS:
		material = ShaderMaterial.new()
		material.shader = FILTER
		material.set_shader_parameter("mode", FILTERS.find(id))
	set_reduced(reduced)
	if _halo == null:
		_halo = GradientTexture2D.new()
		_halo.width = 128
		_halo.height = 128
		_halo.fill = GradientTexture2D.FILL_RADIAL
		_halo.fill_from = Vector2(.5, .5)
		_halo.fill_to = Vector2(1, .5)
		_halo.gradient = Gradient.new()
		_halo.gradient.offsets = PackedFloat32Array([0., .14, .4, 1.])
		_halo.gradient.colors = PackedColorArray([WHITE, Color(WHITE,.72), Color(WHITE,.21), Color(WHITE,0.)])


func set_reduced(reduced: bool) -> void:
	_soft = reduced
	var spec: Dictionary = EffectManager.CATALOG[effect]
	strength = clampf(float(_params.get("intensity", spec.params.intensity.get("default", 0.8))), .1, 1.)
	if reduced:
		strength *= .25
	if material is ShaderMaterial:
		material.set_shader_parameter("strength", strength)


func _process(delta: float) -> void:
	elapsed += delta
	t = elapsed / duration if duration > 0. else 0.
	if t >= 1.:
		hide()
		queue_free()
		return
	var vp: Vector2 = _viewport._vp_size()
	scale = Vector2.ONE * (vp.y / 900.)
	field = vp / scale
	if material:
		material.set_shader_parameter("phase", t)
	else:
		var anchor: String = EffectManager.CATALOG[effect].get("anchor", "stage")
		origin = _viewport._fx_point(_params, anchor, get_parent()) / scale
		if effect == "impact_slash" and _params.has("source") and _viewport.slots_by_char.has(_params.source):
			var start: Vector2 = _viewport._effect_point(_params.source, "body", get_parent(), "weapon") / scale
			origin = start.lerp(origin, smoothstep(0., .55, t))
		modulate.a = strength
		if duration > 0.:
			modulate.a *= smoothstep(0., .09, t) * (1.-smoothstep(.63, 1., t))
	queue_redraw()


func _rand(i: int) -> float:
	return fposmod(sin(127.1 * i + 45.12) * 43758.5453, 1.)


func _ray(angle: float, length: float) -> Vector2:
	return Vector2.from_angle(angle) * length


func _glow(p: Vector2, radius: float, color: Color, ratio := 1.) -> void:
	var extent := Vector2(radius, radius * ratio)
	draw_texture_rect(_halo, Rect2(p - extent, extent * 2.), false, color)


func _line(a: Vector2, b: Vector2, color: Color, width := 3.) -> void:
	draw_line(a, b, Color(color, color.a*.16), width*4., true)
	draw_line(a, b, color, width, true)
	draw_line(a, b, Color(WHITE, color.a*.82), width*.4, true)


func _ring(p: Vector2, r: float, color: Color, width := 2., start := 0., span := TAU) -> void:
	draw_arc(p, r, start, start+span, 84, Color(color, color.a*.21), width*3., true)
	draw_arc(p, r, start, start+span, 84, color, width, true)


func _star(p: Vector2, r: float, color: Color, angle := 0.) -> void:
	if r < 2.:
		return
	_glow(p, r*1.45, Color(color,.65))
	var points := PackedVector2Array()
	for j in 8:
		points.append(p + _ray(angle+j*PI/4., r*(.17 if j%2 else 1.)))
	draw_colored_polygon(points, color.lightened(.6))


func _shard(p: Vector2, direction: Vector2, color: Color, width: float) -> void:
	if direction.length_squared() < 1. or width < .1:
		return
	var wing := direction.orthogonal().normalized() * width
	draw_colored_polygon([p, p+direction*.25+wing, p+direction, p+direction*.25-wing], color)
	draw_colored_polygon([p, p+direction*.25+wing, p+direction], color.lightened(.55))


func _sparks(p: Vector2, color: Color, count: int, radius: float, gravity := 0.) -> void:
	for i in count:
		var travel := _ray(i*2.4, radius*(.22+_rand(i)))
		var head := p+travel*(1.-pow(1.-t, 3.))+Vector2.DOWN*gravity*t*t
		var tail := head - (travel*(1.-t)+Vector2.DOWN*gravity*t)*.22
		draw_line(tail, head, color, 1.+_rand(i)*3., true)
		_glow(head, 13., color)


func _bolt(start: Vector2, end: Vector2, color: Color) -> void:
	var prev := start
	var side := (end-start).normalized().orthogonal()
	for j in range(1, 19):
		var next := start.lerp(end, j/18.) + side * (0. if j == 18 else (_rand(j+int(t*4.)*31)-.5)*76.)
		_glow(next,48., Color(color,.38))
		_line(prev, next, color, 6.-j*.16)
		if j%4 == 2:
			var tip := next + side * (_rand(j)-.5)*220.
			_line(next, tip+Vector2.DOWN*36., color, 2.)
			draw_line(tip+Vector2.DOWN*36., tip+Vector2(-22.,106.), color, 1., true)
		prev = next


func _draw() -> void:
	if material:
		draw_rect(Rect2(Vector2.ZERO, field), WHITE)
		return
	if field.y == 0.:
		return
	match EffectManager.CATALOG[effect].category:
		"自然环境": _weather()
		"情绪表现": _emotion()
		"武侠": _combat()
		"仙侠玄幻", "西方奇幻": _magic()
		"现代都市", "校园恋爱": _city()
		"悬疑恐怖": _horror()
		"科幻赛博": _scifi()
		"战争末世": _battle()


func _weather() -> void:
	var s := elapsed * (.45 if _soft else 1.)
	var w := field.x
	if effect == "lightning":
		var strikes := 1 if _soft else clampi(int(_params.get("count",1)), 1, 3)
		var hit := int(t*strikes)
		var spot := Vector2(w*(.36+_rand(hit)*.28), 760.)
		_glow(spot-Vector2(0,550), 720., Color(ICE,.43))
		_bolt(Vector2(spot.x-157., -20.), spot, ICE)
		return
	if effect == "aurora":
		for i in 130:
			var x := i*w/129.
			var y := 144.+95.*sin(x*.004+s*.45)+54.*cos(x*.009+s*.64)
			_glow(Vector2(x,y), w*.022, Color(JADE.lerp(VIOLET,.5+.5*sin(.005*x+s*.24)),.28), 5.+sin(i*.52+s))
			_glow(Vector2(x,y+69.), w*.018, Color(JADE,.33), 1.8)
		return
	if effect == "sunbeams":
		for i in 8:
			var x := w*(.14+_rand(i)*.92) + 36.*sin(s*.3+i)
			var r := 15.+_rand(i+25)*106.
			draw_colored_polygon([Vector2(x,-10),Vector2(x+r,-10), Vector2(x-400+r,910),Vector2(x-630,910)], Color("ffeeb812"))
		_glow(Vector2(w*.68,0), 500., Color("fff4c3a0"))
	var n: int = {"downpour": 245, "rain": 152, "snow": 112, "fog_veil": 13, "meteor": 7,
		"sandstorm": 150, "sunbeams": 65, "fireflies": 36}.get(effect, 48)
	for i in n:
		var a := _rand(i)
		var b := _rand(i+240)
		var z := .38+.7*_rand(i+480)
		var drift := sin(i+s*z)
		var p := Vector2(a*w, b*900.)
		match effect:
			"rain", "downpour":
				var storm := effect == "downpour"
				var y := fposmod(b+s*z*(1.7 if storm else .95),1.)
				var lean := .47 if storm else .18
				p = Vector2(fposmod(p.x-y*960*lean,w), y*960.-40.)
				draw_line(p, p+Vector2(-lean,1)*z*(62. if storm else 26.), Color(ICE, .52*z), 1.7*z, true)
				if storm and y>.85:
					draw_arc(Vector2(a*w, 680.+z*170.), (y-.85)*145., PI, TAU, 14, Color(ICE,1.-y+.14), 2.,true)
			"snow":
				p.y = fposmod(p.y+95.*s*z,940.)-20.
				p.x += drift*38.
				_glow(p,12.*z,WHITE)
				draw_circle(p,3.*z,WHITE)
			"sakura", "autumn", "bamboo_leaves":
				p = Vector2(fposmod(p.x-s*z*125.+drift*46.,w),fposmod(p.y+s*z*114.,980.)-40.)
				var v := _ray(s*z*1.5+i, z*29.)
				if effect == "sakura":
					draw_set_transform(p, v.angle(), Vector2(1.,.65+.31*drift)*z)
					draw_colored_polygon([Vector2(-13,0),Vector2(-3,-8),Vector2(9,-7),Vector2(13,-4),Vector2(9,0),Vector2(13,4),Vector2(6,8),Vector2(-5,6)], Color("ffd3df"))
					draw_set_transform(Vector2.ZERO)
				elif effect == "autumn":
					for j in range(-2,3):
						_shard(p,v.rotated(.61*j)*(1.-.16*abs(j)),GOLD.lerp(Color("db4121"),a),6.*z)
					draw_line(p, p-v*.55,GOLD,1.8,true)
				else:
					_shard(p-v,v*2.,Color("91cb78"), z*(6.+3.*drift))
			"fireflies", "sunbeams":
				p += Vector2(drift, cos(i+s*.46))*42.
				var light := Color("fff880") if effect == "fireflies" else Color("ffedc6")
				_glow(p, (25. if effect=="fireflies" else 9.)*z, Color(light,.5+.46*drift))
				draw_circle(p,2.5*z,Color(WHITE,.6+.4*drift))
			"embers":
				p.y = 944.-fposmod(p.y+s*185.*z,994.)
				p.x += drift*45.
				_glow(p, 22.*z, Color("ff5816"))
				_shard(p,Vector2(drift*7.,-12.)*z,GOLD,2.*z)
			"fog_veil":
				_glow(Vector2(fposmod(p.x+s*44.*z,w+1280.)-640.,p.y),760.,Color("cbdded51"),.34)
			"sandstorm":
				p.x = fposmod(p.x-s*z*920.,w)
				draw_line(p,p+Vector2(100*z,-14*z),Color("ffce9257"),3.*z,true)
				if i%8 == 0:
					_glow(p,620.,Color("cb914136"),.41)
			"bubbles", "dandelion":
				p.x += drift*41.
				p.y = 942.-fposmod(p.y+s*92.*z,986.)
				if effect == "bubbles":
					_ring(p,18.*z,Color(ICE,.56),1.5)
					draw_circle(p+Vector2(-7,-8)*z, 4.*z,WHITE)
				else:
					draw_line(p,p+Vector2(drift*10.,22.)*z,WHITE,1.6,true)
					for j in 9:
						draw_line(p,p+_ray(PI+j*PI/8.,13.*z),Color(WHITE,.78),1.3,true)
			"meteor":
				var f := fposmod(s*.32*z+b,1.)
				p = Vector2((.4+a)*w-940.*f,710.*f)
				var tail := p + Vector2(298.,-225.)
				draw_colored_polygon([p-Vector2(3,4),p+Vector2(3,4),tail],Color(ICE, .55*sin(f*PI)))
				_star(p, 16.*sin(f*PI)+.1, ICE)


func _emotion() -> void:
	var p := origin
	match effect:
		"shock", "fear":
			var shock := effect == "shock"
			var color := WHITE if shock else Color("71a2c6")
			for i in 90:
				var dir := _ray(i*2.4,1.)
				var outer := p+dir*field.length()*.55 if shock else Vector2(_rand(i)*field.x,-30.)
				var inner := p+dir*(160.+310.*_rand(i)+170.*t) if shock else outer+Vector2.DOWN*(90.+370.*_rand(i)+160.*t)
				var edge := (outer-inner).orthogonal().normalized()*(1.+_rand(i)*13.)
				draw_colored_polygon([outer-edge,outer+edge,inner],Color(color,.38))
		"teardrop":
			for i in 14:
				var u := fposmod(t+.8*_rand(i),1.)
				var pos := Vector2(field.x*_rand(i+37)+9.*sin(i+u*8.), 980.*u*u)
				_glow(pos,21.,Color(ICE,.6),1.6)
				draw_arc(pos,10.,0.,PI*.81,14,WHITE,2.,true)
				draw_line(pos,pos-Vector2(0,120.*u),Color(ICE,.3),8.,true)
		"anger":
			for i in 4:
				var dir := _ray(i*PI*.5+PI*.25, 52.+7.*sin(t*16.))
				var a := p+dir
				var edge := dir.orthogonal()*.53
				draw_polyline([a+dir*.65+edge,a+edge*.24,a,a-edge*.24,a+dir*.65-edge],Color("ff5445"),13.,true)
		"confusion":
			var path := PackedVector2Array()
			for i in 125:
				path.append(p+_ray(i*.145+t*8.,12.+i*.98)*Vector2(1.,.5))
			draw_polyline(path,VIOLET,7.,true)
			_star(path[-1],35.,GOLD)
		"realization":
			_star(p,103.*sin(PI*t),GOLD, .29*t)
			_line(p-Vector2(265.,0.),p+Vector2(265.,0.),GOLD,2.)
			_sparks(p,GOLD,22,160.)
		"silence":
			for i in 3:
				var pos := p+Vector2(53*(i-1),0)
				draw_circle(pos,14.*smoothstep(i*.2,i*.2+.08,t),WHITE)


func _crescent(p: Vector2, angle: float, color: Color, radius: float) -> void:
	var center := p - _ray(angle, radius)
	var prev := center + _ray(angle-1.24,radius)
	for i in range(1,41):
		var u := i/40.
		var next := center + _ray(angle-1.24+u*2.48,radius)
		var thick := sin(u*PI)*19.+1.
		_line(prev,next,color,thick)
		prev = next
	_ring(center,radius+12.,Color(color,.55),2.,angle-1.15,2.48)


func _combat() -> void:
	var p := origin
	var x := smoothstep(0.,.68,t)
	match effect:
		"impact_slash":
			_crescent(p+Vector2(160.*x-89.,0),.2-t*.8,GOLD,225.+124.*x)
			_sparks(p,GOLD,17,208.,76.)
		"dust_puff":
			for i in 20:
				var pos := p+Vector2((_rand(i)-.5)*440.*x,-_rand(i+18)*83.*t)
				_glow(pos, 28.+104.*t, Color("f6d8ae78"),.45+_rand(i)*.41)
		"character_hit", "clash":
			var clash := effect == "clash"
			if clash:
				_line(p+Vector2(-215,-144),p+Vector2(93,64),WHITE,9.)
				_line(p+Vector2(202,-186),p+Vector2(-101,87),ICE,10.)
			_glow(p, 198.-130.*t, GOLD if clash else ROSE)
			_star(p,96.*(1.-t),WHITE,t)
			_sparks(p, GOLD if clash else ROSE, 47 if clash else 20,344. if clash else 150.,155.)
		"sword_wave":
			for i in 3:
				_crescent(p+Vector2(-438.+x*553.-62.*i,0),.0,ICE,218.-34.*i)
			_glow(p,530.,Color(ICE,.62),.08)
		"needles", "arrow":
			var arrow := effect=="arrow"
			for i in (1 if arrow else 7):
				var dir := _ray(.0 if arrow else (3-i)*.062,1.)
				var tip := p+dir*(x-1.)*780.
				if not arrow:
					tip += Vector2(-absi(i-3)*48.,(i-3)*29.)
				var back := tip-dir*(248. if arrow else 86.)
				_line(back, tip, GOLD if arrow else ICE, 4.)
				_shard(tip-dir*45.,dir*45., WHITE, 12. if arrow else 5.)
				if arrow:
					for j in [-1.,1.]:
						_shard(back+dir*33.,Vector2(-58,j*17),ROSE,9.)
		"palm", "whirlwind":
			for i in 6:
				var f := fposmod(t-i*.107,1.)
				if effect == "palm":
					_ring(p,440.*f+1.,Color(GOLD,1.-f),10.-8.*f)
				else:
					draw_set_transform(p+Vector2(54.*sin(i+t*7.),175.-62.*i),-.19,Vector2(1.,.31))
					_ring(Vector2.ZERO,88.+32.*i,WHITE,14.,f*TAU,4.1)
					draw_set_transform(Vector2.ZERO)
		"afterimage":
			for i in 6:
				var a := p+Vector2((x-1.)*450.-78.*i,10.*sin(i+.4))
				_glow(a,65.,Color(ICE,.6-i*.09),2.8)
				for j in 7:
					var y := 210.*_rand(j)-105.
					draw_line(a+Vector2(0,y), a+Vector2(-175.,y), Color(ICE,.5-i*.08), 3., true)
		"sword_draw":
			var tip := p+Vector2(-345.,44.).lerp(Vector2(300.,-36.),x)
			_line(p+Vector2(-365,47),tip,ICE,7.)
			_star(tip,91.,ICE,t*.65)
		"cross_cut", "scratches":
			var claws := effect=="scratches"
			for i in (3 if claws else 2):
				var dir := _ray(-1. if claws else PI*.25+i*PI*.5,1.)
				var start := p-dir*303.+Vector2(91.*(i-1) if claws else 0.,0.)
				var length := smoothstep(i*.14,.32+i*.14,t)*606.
				if length > 1.:
					_shard(start,dir*length,Color("b2163e") if claws else GOLD,16.)
					_line(start,start+dir*length,ROSE if claws else WHITE)


func _seal(p: Vector2, tao: bool) -> void:
	var color := JADE if tao else VIOLET
	var radius := 80.+180.*smoothstep(0.,.39,t)
	_glow(p,radius*1.6, Color(color,.46),.36)
	draw_set_transform(p,0.,Vector2(1.,.38))
	for r in [1., .94, .68, .62]:
		_ring(Vector2.ZERO,radius*r,color,5. if r==1. else 2.)
	for i in 48:
		var a := i*TAU/48.-t
		draw_line(_ray(a,radius*.95),_ray(a,radius*(.88 if i%4 else .79)),WHITE,2.,true)
	if tao:
		for i in 8:
			var a := i*PI*.25+t
			for j in 3:
				var c := _ray(a,radius*(.722+j*.065))
				var edge := _ray(a+PI*.5, radius*.13)
				var gap := .16 if ((i>>j)&1) else 0.
				draw_line(c-edge,c-gap*edge,color,6.,true)
				draw_line(c+edge,c+gap*edge,color,6.,true)
		_yinyang(Vector2.ZERO,radius*.51,t*PI)
	else:
		for i in 6:
			var a := i*PI/3.+t
			_line(_ray(a,radius*.88),_ray(a+TAU/3.,radius*.88),color)
			_star(_ray(a,radius*.88),21.,WHITE)
	draw_set_transform(Vector2.ZERO)
	for i in 16:
		var a := i*2.4+t
		var foot := p+_ray(a,radius)*Vector2(1.,.38)
		var f := fposmod(_rand(i)+t*2.,1.)
		draw_line(foot,foot-Vector2(0,221.*f),Color(color,1.-f),2.,true)


func _yinyang(p: Vector2, r: float, angle: float) -> void:
	draw_circle(p,r,WHITE)
	var half := PackedVector2Array()
	for i in 65:
		half.append(p+_ray(angle+PI*i/64.,r))
	draw_colored_polygon(half,Color("13223a"))
	for i in 2:
		var c := p+_ray(angle+PI*i,r*.5)
		draw_circle(c,r*.5,WHITE if i else Color("13223a"))
		draw_circle(c,r*.124,Color("13223a") if i else WHITE)
	_ring(p,r,JADE,4.)


func _magic() -> void:
	var p := origin
	var x := smoothstep(0.,.65,t)
	match effect:
		"magic_circle", "summon":
			_seal(p, effect=="magic_circle")
		"gather", "portal":
			var portal := effect=="portal"
			var color := VIOLET if portal else JADE
			var stretch := Vector2(.76,1.26) if portal else Vector2.ONE
			var r := 165.*x if portal else 3.
			for i in 66:
				var u := fposmod(t*1.24+_rand(i),1.)
				var a := i*2.4+u*2.
				var radius := r+(1.-u)*(88. if portal else 435.)
				var head := p+_ray(a,radius)*stretch
				_line(head,p+_ray(a-.16,radius+23.)*stretch,Color(color,u),3.)
				_glow(head,28.,Color(color,u))
			_glow(p,200.*x+.1,color)
			if portal:
				draw_set_transform(p,.0,stretch)
				draw_circle(Vector2.ZERO,r,Color("220d38"))
				_ring(Vector2.ZERO,r,VIOLET,10.)
				_ring(Vector2.ZERO,r*.93,WHITE,2.)
				draw_set_transform(Vector2.ZERO)
		"tribulation":
			_glow(p,366.,Color(VIOLET,.54))
			for i in 3:
				_bolt(Vector2(p.x+(i-1)*270.,-35.),p+Vector2(40.*(i-1),.0),VIOLET)
			_star(p,90.,WHITE)
			_sparks(p,VIOLET,42,370.,110.)
		"qi_barrier", "shield":
			var r := 200.*x+24.
			if effect == "qi_barrier":
				for i in 10:
					draw_set_transform(p,i*.31,Vector2(1.,.72))
					_ring(Vector2.ZERO, r+16.*sin(t*5.+i),Color(GOLD,.78),5.,i-t*5.,PI)
				draw_set_transform(Vector2.ZERO)
			else:
				for i in range(-3,4):
					for j in range(-3,4):
						var v := Vector2(i*66.,(j+.5*(i&1))*76.)
						if v.length() < r:
							var pts := PackedVector2Array()
							for k in 7:
								pts.append(p+v+_ray(k*TAU/6.,41.))
							draw_colored_polygon(pts.slice(0,6),Color(ICE,.13+.1*sin(t*6.+i)))
							draw_polyline(pts,ICE,2.,true)
			_ring(p,r+22.,ICE if effect=="shield" else GOLD,4.)
		"breakthrough", "ascend", "fire_pillar":
			var fire := effect == "fire_pillar"
			var color := Color("ff6514") if fire else (GOLD if effect=="breakthrough" else JADE)
			for i in 35:
				var u := fposmod(t*2.+_rand(i+55),1.)
				var pos := p+Vector2((_rand(i)-.5)*278.*(1.-u*.61),-u*514.)
				if fire:
					_glow(pos,92.*(1.-u)+16.,color,1.8)
					_shard(pos, Vector2(sin(t*13.+i)*34.,-102.),Color(GOLD,.68),17.*(1.-u))
				else:
					_line(pos,pos-Vector2(0.,u*202.),Color(color,1.-u),5.)
			_glow(p,195.,color,.31)
			if effect == "breakthrough":
				_sparks(p,GOLD,65,400.)
				_ring(p,400.*x,WHITE,7.)
			elif not fire:
				_glow(p-Vector2(0,296),105.,Color(WHITE,.73),5.5)
		"sword_rain", "blade_orbit":
			var orbit := effect=="blade_orbit"
			for i in (9 if orbit else 18):
				var a := t*4.+i*TAU/9.
				var pos := p + _ray(a,294.)*Vector2(1.,.46) if orbit else p+Vector2((_rand(i)-.5)*796.,-840.+fposmod(_rand(i+26)+t,1.)*1220.)
				var dir := _ray(a+1.57 if orbit else 1.98,142.)
				_shard(pos,dir,ICE,10.)
				_line(pos+dir.orthogonal()*.17,pos-dir.orthogonal()*.17,GOLD,6.)
				_line(pos,pos-dir*.23,GOLD,5.)
				_glow(pos,75.,Color(ICE,.55))
		"lotus":
			for j in 2:
				for i in range(-4,5):
					var v := _ray(-PI*.5+i*(.14+x*.29)+.11*j, (210.-55.*j)*x)
					if v.length() > 1.:
						_shard(p,v, Color("f78fc5") if j else GOLD,47.*x)
			_glow(p,195.,GOLD,.4)
		"talisman":
			draw_set_transform(p,.14*sin(t*7.))
			draw_rect(Rect2(-55,-152,110,300),Color("ffca4d"))
			draw_rect(Rect2(-47,-142,94,274), Color("bc3720"),false,3.)
			for i in 14:
				draw_line(Vector2(36.*sin(i*2.),i*16.-122.),Vector2(38.*cos(i*3.),i*16.-84.),Color("b52721"),7.,true)
			draw_set_transform(Vector2.ZERO)
			_glow(p+Vector2(0,150.-t*310.),176.,GOLD,.39)
			_sparks(p,GOLD,28,140.,-95.)
		"soul":
			for i in 4:
				var pos := p+Vector2(62.*sin(t*5.-i*.53), 94.+i*34.-345.*t)
				_glow(pos,74.,Color(JADE,.82-i*.17),2.)
				_glow(pos-Vector2(0,38),41.,Color(WHITE,.9-i*.2))
		"yin_yang":
			_yinyang(p,150.*x+12.,TAU*t)
			for i in 2:
				_ring(p,192.,GOLD,5.,PI*i-t*4.,2.6)
		"chains":
			for i in 4:
				var dir := _ray(.54+i*PI*.5,1.)
				for j in 16:
					draw_set_transform(p+dir*(j*41.+352.*(1.-x)+26.),dir.angle(),Vector2(1.,.6 if j%2 else .17))
					_ring(Vector2.ZERO,26.,GOLD,5.)
			draw_set_transform(Vector2.ZERO)
			_glow(p,99.*x,VIOLET)
		"rift":
			for j in 2:
				var prev := p-Vector2(0,323.)
				for i in range(1,19):
					var f := i/18.
					var next := p+Vector2(((_rand(i)-.5)*57.+(2*j-1)*65.*x)*sin(f*PI), 646.*(f-.5))
					draw_colored_polygon([prev,next,p+Vector2(0.,1.)], Color("130f27"))
					_line(prev,next,VIOLET,7.)
					prev = next
			_sparks(p,VIOLET,28,335.)
		"fireball", "ice_lance":
			var fire := effect == "fireball"
			var head := p-Vector2(650.,-92.)*(1.-x)
			for i in 23:
				var u := i/23.
				var pos := head+Vector2(-252.*u,sin(i+t*10.)*46.*u)
				if fire:
					_glow(pos,108.-u*82.,Color("ff6118"),.85)
				else:
					_shard(pos,Vector2(134.*(1.-u),0),Color(ICE,.75),25.*(1.-u))
			_glow(head,64.,WHITE)
			if x>.94:
				_sparks(head,GOLD if fire else ICE,29,153.)
		"heal":
			_glow(p,264.,Color(JADE,.5))
			for i in 12:
				var u := fposmod(t+_rand(i),1.)
				var pos := p+Vector2((_rand(i+88)-.5)*369.,210.-436.*u)
				for j in 2:
					var v := _ray(j*PI/2.,18.+8.*sin(i))
					_line(pos-v,pos+v,JADE,9.)
		"vines":
			for i in 3:
				var prev := p+Vector2(0.,234.)
				for j in 46:
					var u := j*x/46.
					var pos := p+Vector2(142.*sin(u*14.+i*1.4),234.-530.*u)
					draw_line(prev,pos,Color("64b154"),10.,true)
					if j%4==0:
						_shard(pos,Vector2(55.*sin(i+j),-46.),JADE,13.)
					prev = pos
		"curse", "eyes":
			for i in (2 if effect=="eyes" else 1):
				var pos := p if effect=="curse" else p+Vector2((i*2-1)*121.,0.)
				var color := VIOLET if effect=="curse" else Color("ff353c")
				draw_set_transform(pos,0.,Vector2(1.,.47*x+.01))
				draw_circle(Vector2.ZERO,107.,Color("1a041f"))
				_ring(Vector2.ZERO,109.,color,6.)
				draw_set_transform(Vector2.ZERO)
				_glow(pos,61.,color)
				_ring(pos,35.,color,5.)
				_shard(pos-Vector2(0,39),Vector2(0,78),Color("110512"),12.)
				if effect=="curse":
					_ring(pos,168.,color,4.,t*5.,4.8)
					_sparks(pos,color,26,210.)
		"frost":
			for i in 6:
				var v := _ray(i*TAU/6.,240.*x)
				_line(p,p+v,ICE,7.)
				for j in 4:
					var pos := p+v*(.34+j*.14)
					for sign_y in [-1.,1.]:
						_line(pos,pos+v.rotated(sign_y*.83)*.24,ICE,4.)
			_glow(p,215.,Color(ICE,.62))


func _city() -> void:
	var p := origin
	var w := field.x
	match effect:
		"headlights", "siren":
			for i in 2:
				var siren := effect=="siren"
				var pos := Vector2(w*(1.6*t-.36)+243.*i, 475.)
				var color := (Color("ff3048") if i else Color("398aff")) if siren else Color("ffedae")
				if siren:
					pos = Vector2(w*(.5+.53*cos(t*TAU+i*PI)),270.)
					_glow(pos,w*.57,Color(color,.79))
				else:
					draw_colored_polygon([pos,pos+Vector2(181.,438.),pos+Vector2(-399.,438.)],Color(color,.21))
				_glow(pos,328.,color,.48)
				_glow(pos,105.,WHITE,.23)
		"neon":
			for i in 74:
				var u := fposmod(t*.56+_rand(i+71),1.)
				var color := ROSE if i%3 else ICE
				var pos := Vector2(_rand(i)*w, 365.+538.*u)
				_glow(pos,15.+u*57.,Color(color,.74),.19)
				draw_line(pos,pos+Vector2(0,105.*u),Color(color,.35),3.,true)
		"fireworks":
			for i in 4:
				var u := clampf((t-i*.126)*1.7,0.,1.)
				var pos := p+Vector2(sin(i*4.)*387.,cos(i*7.)*95.-106.)
				var color: Color = [GOLD,ICE,ROSE,JADE][i]
				if u<.18:
					_glow(pos+Vector2(0,3311.*(.18-u)),17.,color,4.)
				else:
					var f := (u-.18)/.82
					for j in 54:
						var v := _ray(j*2.4,(.36+_rand(j))*159.)
						var head := pos+v*(1.-pow(1.-f,3.))+Vector2.DOWN*f*f*155.
						draw_line(head,head-v*(1.-f)*.19,Color(color,1.-f),2.,true)
						_glow(head,14.,Color(color,1.-f))
		"confetti":
			for i in 140:
				var pos := Vector2(w*_rand(i)+44.*sin(i+t*8.), fposmod(_rand(i+4)+t*1.44,1.)*952.-26.)
				draw_set_transform(pos,t*11.+i,Vector2(1.,cos(t*18.+i)))
				draw_rect(Rect2(-6,-14,12,28),[ROSE,JADE,GOLD,ICE,VIOLET][i%5])
			draw_set_transform(Vector2.ZERO)
		"notification":
			p.y -= 70.*smoothstep(.0,.28,t)
			draw_rect(Rect2(p-Vector2(132,61),Vector2(264,122)), Color("102a46"))
			draw_rect(Rect2(p-Vector2(132,61),Vector2(264,122)), ICE,false,4.)
			draw_colored_polygon([p+Vector2(-81,60),p+Vector2(-41,60),p+Vector2(-81,88)],ICE)
			for i in 3:
				draw_circle(p+Vector2((i-1)*51,0),10.+3.*sin(i+t*11.),WHITE)
			_star(p+Vector2(135,-61),37.,GOLD,t)
		"train":
			for i in 6:
				var x := w*(fposmod(i/6.+t*2.,1.)*1.5-.24)
				draw_rect(Rect2(x,-16.,w*.057,940.),Color("040c1cbe"))
				_glow(Vector2(x,370.),115.,Color("fecc8473"),3.)
		"hearts":
			for i in 15:
				var f := fposmod(_rand(i)+t,1.)
				var pos := p+Vector2(sin(9.*i+f)*193.,196.-f*463.)
				var r := 8.+19.*_rand(i+41)
				_glow(pos,r*3.,ROSE)
				for j in [-1.,1.]:
					draw_circle(pos+Vector2(j*r*.64,0),r*.82,ROSE)
				draw_colored_polygon([pos+Vector2(-r*1.33,r*.45),pos-Vector2(0,r*.32),pos+Vector2(r*1.33,r*.45),pos+Vector2(0,r*1.84)],ROSE)
				draw_circle(pos-Vector2(.76,.31)*r,r*.19,WHITE)
		"twinkle":
			for i in 20:
				var pos := p+_ray(i*2.4,65.+_rand(i)*234.)
				_star(pos,7.+44.*pow(sin(t*8.+i),4.),GOLD,t+i)
		"blush":
			for side in [-1,1]:
				var pos := p+Vector2(side*96.,0.)
				_glow(pos,111.,ROSE,.52)
				for i in range(-2,3):
					draw_line(pos+Vector2(i*13.,13.),pos+Vector2(i*13.+10.,-14.),ROSE,4.,true)
		"envelope":
			var edge := Vector2(141,0)
			var corner := p-Vector2(0,74)
			draw_rect(Rect2(corner-edge, Vector2(282,158)),Color("ffefdc"))
			var flap := 116.-222.*smoothstep(0.,.52,t)
			if absf(flap)>1.:
				draw_colored_polygon([corner-edge,corner+edge,corner+Vector2(0,flap)],ROSE)
			var y := 125.*smoothstep(.48,.8,t)
			draw_rect(Rect2(corner-Vector2(104,y), Vector2(208,y)), WHITE)
			for i in 3:
				draw_line(corner-Vector2(82,y*(i+1)*.21),corner+Vector2(66,-y*(i+1)*.21),ROSE,3.,true)
			draw_polyline([corner-edge,p+Vector2(0,46),corner+edge], ROSE,4.,true)
			_star(p+Vector2(0.,41.),35.,GOLD,t)
		"ribbon":
			for i in 3:
				var path := PackedVector2Array()
				for j in 90:
					var x := field.x*j/89.
					path.append(Vector2(x,415.+i*59.+213.*sin(x*.007+t*6.+i*.53)))
				draw_polyline(path,[ROSE,GOLD,WHITE][i],13.,true)
		"bokeh":
			for i in 39:
				var pos := Vector2(_rand(i)*w, fposmod(_rand(i+66)-t*.4,1.)*1200.-150.)
				var r := 48.+_rand(i+25)*122.
				var color := ROSE.lerp(GOLD,_rand(i+31))
				draw_circle(pos,r,Color(color,.18))
				_ring(pos,r,Color(WHITE,.18),3.)


func _horror() -> void:
	var p := origin
	var dark := Color("090411")
	match effect:
		"shadow":
			var pos := Vector2(field.x*1.6*t-190.,420.+55.*cos(t*6.))
			for i in 12:
				_glow(pos+Vector2(-31.*i,i*9.-38.),196.,Color(dark,.82-i*.065),2.4)
			_glow(pos+Vector2(43.,-162.),117.,dark,1.25)
			draw_circle(pos+Vector2(43.,-162.),61.,dark)
			draw_colored_polygon([pos+Vector2(44,-157),pos+Vector2(123,-68),pos+Vector2(43,73),pos+Vector2(-267,303),pos+Vector2(-139,-37)],dark)
		"blood":
			for i in 35:
				var pos := p+_ray(i*2.4,276.*_rand(i)*smoothstep(0.,.32,t))
				var red := Color("99122d")
				var r := 3.+21.*pow(_rand(i+57),4.)
				draw_circle(pos,r,red)
				draw_line(pos,pos+Vector2(0,r*5.*t*t),red,r*.52,true)
		"scratches": _combat()
		"eyes": _magic()
		"black_mist":
			for i in 64:
				var pos := p+_ray(i*2.4,(1.-t)*655.+_rand(i)*380.)*Vector2(1.7,1.)
				_glow(pos,369.,Color(dark,.94))


func _scifi() -> void:
	var p := origin
	match effect:
		"hologram":
			draw_set_transform(p+Vector2(0,139),0.,Vector2(1.,.28))
			_ring(Vector2.ZERO,175.,ICE,8.)
			draw_set_transform(Vector2.ZERO)
			_glow(p,184.,Color(ICE,.5),1.5)
			for i in 28:
				var y := i*11.-164.
				var w := 93.+sin(i*.33+t*7.)*24.
				draw_line(p+Vector2(-w,y),p+Vector2(w,y),Color(ICE,.5+.38*sin(i-t*18.)),4.)
			for j in 2:
				var last := p
				for i in 5:
					var v := _ray(i*PI/2.+t*3.,104.)*Vector2(1.,.48)
					var pos := p+v+Vector2(0,j*155.-77.)
					if i>0:
						_line(last,pos,JADE)
					if j==0:
						_line(pos,pos+Vector2(0,155),JADE)
					last = pos
		"laser":
			var start := Vector2(-28.,p.y+131.)
			_line(start,start.lerp(p,smoothstep(0.,.25,t)),ICE,30.*sin(t*PI)+1.)
			if t>.22:
				_star(p,101.,ICE)
				_sparks(p,ICE,35,196.)
		"warp":
			for i in 132:
				var f := fposmod(_rand(i)+t*1.6,1.)
				var v := _ray(i*2.4,field.length()*.6*f*f)
				_line(p+v*.48,p+v,Color(ICE,f),1.+f*4.)
		"reticle":
			var r := 118.+219.*(1.-smoothstep(0.,.61,t))
			for i in 4:
				var a := i*PI*.5
				_ring(p,r,ROSE,6.,a+t*2.,1.1)
				_line(p+_ray(a,r*.7),p+_ray(a,r*1.3),WHITE)
			_ring(p,74.,ROSE)
			draw_circle(p,7.,ROSE)
		"data_stream":
			for i in 42:
				var pos := Vector2(field.x*(i+.5)/42.,fposmod(_rand(i)+t*(1.+_rand(i+1)),1.)*1300.)
				for j in 14:
					var digit := Rect2(pos-Vector2(5,j*22), Vector2(10,15))
					draw_rect(digit, Color(JADE,1.-j*.07),false,2.)
					if _rand(i*14+j+int(t*8))>.5:
						draw_line(digit.position,digit.end,JADE,2.)
		"emp":
			for i in 14:
				var r := 492.*t
				_bolt(p+_ray(i*TAU/14.,r),p+_ray((i+1)*TAU/14.,r),ICE)
			_ring(p,519.*t,ICE,7.)
			_glow(p,310.*t,Color(ICE,.63))
		"dissolve":
			for i in 180:
				var f := _rand(i)*t
				var pos := p+Vector2((i%12-6)*22.+344.*f,(floori(i/12.)-7)*22.-254.*f)
				draw_rect(Rect2(pos, Vector2.ONE*20.*(1.-f)),Color(ICE,1.-f))
		"circuit":
			for i in 24:
				var dir := Vector2.RIGHT if i%2 else Vector2.LEFT
				var a := p + Vector2(dir.x*field.x*.51,(i-11.5)*35.)
				var b := a-dir*field.x*(.12+_rand(i)*.2)
				var c := b-dir*102.+Vector2(0.,-signf(a.y-p.y)*102.)
				var path := PackedVector2Array([a,b,b.lerp(c,smoothstep(0.,.6,t)),c.lerp(c-dir*155.,smoothstep(.6,.9,t))])
				if t<.6:
					path.resize(3)
				draw_polyline(path,JADE,3.,true)
				_glow(path[-1],20.,JADE)
				_ring(path[-1],8.,WHITE)


func _battle() -> void:
	var p := origin
	match effect:
		"explosion", "smoke", "airstrike":
			var smoke := effect=="smoke"
			var s := t
			if effect=="airstrike":
				p.y += 146.
				if t<.45:
					for i in 5:
						var pos := p+Vector2((i-2)*137.,0.)+Vector2(430,-830)*(.45-t)*2.
						_line(pos,pos+Vector2(110,-205),GOLD,9.)
						_glow(pos,55.,GOLD)
					return
				s = (t-.45)/.55
			for i in 29:
				var pos := p+_ray(i*2.4,304.*_rand(i)*sqrt(s))*Vector2(1.,.68)
				pos.y -= s*(431. if smoke else 171.)*_rand(i+18)
				_glow(pos,98.+111.*s, Color("504a4bce") if smoke else Color("481a13bb"))
				if not smoke:
					_glow(pos,136.*(1.-s),Color("fe5714"))
			if not smoke:
				_glow(p,345.*(1.-s),GOLD)
				_ring(p,445.*sqrt(s),Color(GOLD,1.-s),5.)
				_sparks(p,GOLD,63,469.,260.)
		"muzzle":
			_glow(p,220.,GOLD)
			for j in range(-3,4):
				_shard(p,_ray(.4*j,325./(1.+abs(j))),WHITE,23.)
			_sparks(p,GOLD,15,148.)
		"bullet":
			for i in 17:
				var a := i*TAU/17.
				_shard(p,_ray(a,55.+_rand(i)*136.),Color("15131b"),6.)
			draw_circle(p,45.,Color("090a0d"))
			_ring(p,47.,Color("ac9e8b"),6.)
			_sparks(p,GOLD,14,136.,95.)
		"debris":
			for i in 40:
				var v := Vector2(930.*(_rand(i)-.5), -220.-_rand(i+27)*622.)
				var pos := p+v*t+Vector2.DOWN*863.*t*t
				_shard(pos,_ray(i+t*13.,17.+_rand(i+16)*40.),Color("827464"),14.)
		"tracer":
			for i in 14:
				var u := fposmod(t*1.63+_rand(i),1.)
				var head := Vector2(field.x*u,field.y*_rand(i+14)-u*120.)
				_line(head-Vector2(218,-18),head,GOLD,3.)
				_glow(head,22.,GOLD)
		"fallout":
			draw_rect(Rect2(Vector2.ZERO,field),Color("6975374d"))
			for i in 128:
				var pos := Vector2(fposmod(_rand(i)+t*.14,1.)*field.x,fposmod(_rand(i+129)+t*.46,1.)*903.)
				draw_rect(Rect2(pos,Vector2(5,9)),Color("e1dda8a0") if i%3 else Color("3a3c36"))
