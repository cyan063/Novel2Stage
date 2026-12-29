extends RefCounted


static func evaluate(expr: Variant, variables: Dictionary) -> bool:
	if expr == null:
		return true
	var trimmed: String = str(expr).strip_edges()
	if trimmed == "" or trimmed == "null":
		return true
	for or_part in trimmed.split("||"):
		var and_ok: bool = true
		for and_part in or_part.strip_edges().split("&&"):
			if not _eval_atom(and_part.strip_edges(), variables):
				and_ok = false
				break
		if and_ok:
			return true
	return false


static func _eval_atom(atom: String, variables: Dictionary) -> bool:
	if atom == "":
		return true
	for op in ["==", "!=", ">=", "<=", ">", "<"]:
		var pos: int = atom.find(op)
		if pos > 0:
			var var_name: String = atom.substr(0, pos).strip_edges()
			var raw_rhs: String = atom.substr(pos + op.length()).strip_edges()
			var lhs: Variant = variables.get(var_name, 0)
			if raw_rhs == "true" or raw_rhs == "false":
				var b_rhs: bool = (raw_rhs == "true")
				var b_lhs: bool = bool(variables.get(var_name, false))
				return (b_lhs == b_rhs) if op == "==" else (b_lhs != b_rhs)
			var f_rhs: float = raw_rhs.to_float()
			var f_lhs: float = float(lhs) if (typeof(lhs) == TYPE_INT or typeof(lhs) == TYPE_FLOAT) else 0.0
			match op:
				"==": return f_lhs == f_rhs
				"!=": return f_lhs != f_rhs
				">=": return f_lhs >= f_rhs
				"<=": return f_lhs <= f_rhs
				">": return f_lhs > f_rhs
				"<": return f_lhs < f_rhs
	if atom.begins_with("!"):
		return not bool(variables.get(atom.substr(1).strip_edges(), false))
	return bool(variables.get(atom, false))
