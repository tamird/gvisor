// Copyright 2020 The gVisor Authors.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

package checklocks

import (
	"go/token"
	"go/types"
	"maps"
	"slices"
	"strings"

	"golang.org/x/tools/go/ssa"
)

func gcd(a, b atomicAlignment) atomicAlignment {
	for b != 0 {
		a, b = b, a%b
	}
	return a
}

// typeAlignment returns the type alignment for the given type.
func (pc *passContext) typeAlignment(pkg *types.Package, obj types.Object) atomicAlignment {
	requiredOffset := atomicAlignment(1)
	if pc.pass.ImportObjectFact(obj, &requiredOffset) {
		return requiredOffset
	}

	switch x := obj.Type().Underlying().(type) {
	case *types.Struct:
		fields := make([]*types.Var, x.NumFields())
		for i := 0; i < x.NumFields(); i++ {
			fields[i] = x.Field(i)
		}
		offsets := pc.pass.TypesSizes.Offsetsof(fields)
		for i := 0; i < x.NumFields(); i++ {
			// Check the offset, and then assuming that this offset
			// aligns with the offset for the broader type.
			fieldRequired := pc.typeAlignment(pkg, fields[i])
			if offsets[i]%int64(fieldRequired) != 0 {
				// The offset of this field is not compatible.
				pc.maybeFail(fields[i].Pos(), "have alignment %d, need %d", offsets[i], fieldRequired)
			}
			// Ensure the requiredOffset is the LCM of the offset.
			requiredOffset *= fieldRequired / gcd(requiredOffset, fieldRequired)
		}
	case *types.Array:
		// Export direct alignment requirements.
		if named, ok := types.Unalias(x.Elem()).(*types.Named); ok && !hasTypeParams(named) {
			requiredOffset = pc.typeAlignment(pkg, named.Obj())
		}
	default:
		// Use the compiler's underlying alignment.
		requiredOffset = atomicAlignment(pc.pass.TypesSizes.Alignof(obj.Type().Underlying()))
	}

	if pkg == obj.Pkg() {
		// Cache as an object fact, to subsequent calls. Note that we
		// can only export object facts for the package that we are
		// currently analyzing. There may be no exported facts for
		// array types or alias types, for example.
		pc.pass.ExportObjectFact(obj, &requiredOffset)
	}

	return requiredOffset
}

// hasTypeParams returns true iff the named type has type parameters.
func hasTypeParams(typ *types.Named) bool {
	return typ.TypeParams() != nil && typ.TypeParams().Len() > 0
}

// checkTypeAlignment checks the alignment of the given type.
//
// This calls typeAlignment, which resolves all types recursively. This method
// should be called for all types individual to ensure full coverage.
func (pc *passContext) checkTypeAlignment(pkg *types.Package, typ *types.Named) {
	if !hasTypeParams(typ) {
		_ = pc.typeAlignment(pkg, typ.Obj())
	}
}

// atomicRules specifies permitted access modes.
type atomicRules int

const (
	nonAtomic atomicRules = iota
	readWriteAtomic
	readOnlyAtomic
	mixedAtomic
	readOnlyMixedAtomic
)

// functionPackage also resolves methods from indirectly imported packages,
// which buildssa may represent using type information without an SSA package.
func functionPackage(fn *ssa.Function) *types.Package {
	if pkg := fn.Package(); pkg != nil {
		return pkg.Pkg
	}
	obj, ok := fn.Object().(*types.Func)
	if !ok || fn.Signature.Recv() == nil {
		return nil
	}
	recv := obj.Type().(*types.Signature).Recv()
	// Wrappers may retain the original method object but change or remove
	// its receiver. They must not inherit the method's atomic privileges.
	if recv == nil || !types.Identical(fn.Signature.Recv().Type(), recv.Type()) {
		return nil
	}
	return obj.Pkg()
}

// checkAtomicCall checks whether inst accesses the value atomically.
func (pc *passContext) checkAtomicCall(inst ssa.Instruction, value ssa.Value, ar atomicRules) {
	allowNonAtomicRead := ar == mixedAtomic || ar == readOnlyMixedAtomic
	switch x := inst.(type) {
	case *ssa.Call, *ssa.Defer, *ssa.Go:
		if _, immediate := x.(*ssa.Call); !immediate {
			// Values combining atomic and mutex requirements need their locks
			// checked at execution, not argument evaluation. Conservatively
			// reject deferred and goroutine calls for those values.
			if ar != readWriteAtomic && ar != nonAtomic {
				break
			}
			// Honor force annotations as for other unsupported uses below.
			if _, ok := pc.forced[pc.positionKey(inst.Pos())]; ok {
				return
			}
		}
		call := x.(ssa.CallInstruction).Common()
		if call.IsInvoke() {
			if ar != nonAtomic {
				// This is an illegal interface dispatch.
				pc.maybeFail(inst.Pos(), "dynamic dispatch with atomic-only field")
			}
			return
		}
		fn, ok := call.Value.(*ssa.Function)
		if !ok {
			if ar != nonAtomic {
				// This is an illegal call to a non-static function.
				pc.maybeFail(inst.Pos(), "dispatch to non-static function with atomic-only field")
			}
			return
		}
		// Generic instantiation wrappers may have no package of their own.
		if origin := fn.Origin(); origin != nil {
			fn = origin
		}
		pkg := functionPackage(fn)
		if pkg == nil {
			if ar != nonAtomic {
				// This is a call to some shared wrapper function.
				pc.maybeFail(inst.Pos(), "dispatch to shared function or wrapper")
			}
			return
		}
		if path := pkg.Path(); path != "sync/atomic" && path != "gvisor.dev/gvisor/pkg/atomicbitops" {
			if ar != nonAtomic {
				// This is an illegal call to a non-atomic package function.
				pc.maybeFail(inst.Pos(), "dispatch to non-atomic function with atomic-only field")
			}
			return
		}
		// Only the receiver (or first argument to a free function) is the
		// atomic location. Storing the field's address as a pointer payload
		// would let later accesses bypass its atomic requirement.
		if len(call.Args) == 0 || call.Args[0] != value {
			break
		}
		if ar == nonAtomic {
			if fn.Signature.Recv() != nil {
				// Always allow calls to methods of atomic wrappers such as
				// atomic.Int32 introduced in Go 1.19 when no annotation exists.
				return
			}
			// We are *not* expecting an atomic dispatch.
			if _, ok := pc.forced[pc.positionKey(inst.Pos())]; !ok {
				pc.maybeFail(inst.Pos(), "unexpected call to atomic function")
			}
		}
		if pkg.Path() == "gvisor.dev/gvisor/pkg/atomicbitops" && strings.HasPrefix(fn.Name(), "Racy") {
			// Racy methods are non-atomic. Mixed access permits non-atomic
			// reads under the lock, but writes must remain atomic for
			// concurrent lock-free readers.
			if ar != nonAtomic && (!allowNonAtomicRead || fn.Name() != "RacyLoad") {
				if _, ok := pc.forced[pc.positionKey(inst.Pos())]; !ok {
					pc.maybeFail(inst.Pos(), "non-atomic operation %s on atomic-only field", fn.Name())
				}
			}
			return
		}
		if (ar == readOnlyAtomic || ar == readOnlyMixedAtomic) &&
			!strings.HasPrefix(fn.Name(), "Load") {
			// We are not allowing any writes in this context.
			if _, ok := pc.forced[pc.positionKey(inst.Pos())]; !ok {
				pc.maybeFail(inst.Pos(), "unexpected call to atomic write function, is a lock missing?")
			}
			return
		}
		return // Don't hit common case.
	case *ssa.ChangeType:
		// Allow casts for atomic values, but nothing else.
		if refs := x.Referrers(); refs != nil && len(*refs) == 1 {
			pc.checkAtomicCall((*refs)[0], x, ar)
			return
		}
	case *ssa.UnOp:
		if x.Op == token.MUL && allowNonAtomicRead {
			// This is allowed; this is a strict reading.
			return
		}
	}
	if ar != nonAtomic {
		// This is something else entirely.
		if _, ok := pc.forced[pc.positionKey(inst.Pos())]; !ok {
			pc.maybeFail(inst.Pos(), "illegal use of atomic-only field by %T instruction", inst)
		}
		return
	}
}

func resolveStruct(typ types.Type) (*types.Struct, bool) {
	if typ == nil {
		return nil, false
	}
	// Most pointer chains are very short (<= 2).
	// Use a small fixed array on stack to avoid allocation.
	var buf [4]types.Type
	visited := buf[:0]

	for {
		for _, v := range visited {
			if v == typ {
				return nil, false
			}
		}
		visited = append(visited, typ)

		switch u := typ.Underlying().(type) {
		case *types.Struct:
			return u, true
		case *types.Pointer:
			typ = u.Elem()
		default:
			return nil, false
		}
	}
}

func (pc *passContext) applyTypeAliases(ls *lockState, v ssa.Value) {
	for v != nil {
		var ltf lockTypeFacts
		pc.importLockTypeFacts(v.Type(), &ltf)
		for _, alias := range ltf.Aliases {
			ls.addAlias(makeResolvedValue(v, alias.Left), makeResolvedValue(v, alias.Right))
		}
		switch x := v.(type) {
		case *ssa.Field:
			v = x.X
		case *ssa.FieldAddr:
			v = x.X
		case *ssa.UnOp:
			if x.Op != token.MUL {
				return
			}
			v = x.X
		default:
			return
		}
	}
}

func findField(typ types.Type, field int) (types.Object, bool) {
	structType, ok := resolveStruct(typ)
	if !ok || field >= structType.NumFields() {
		return nil, false
	}
	return structType.Field(field), true
}

// almostInst is a generalization over ssa.Field, ssa.FieldAddr, ssa.Global.
type almostInst interface {
	Pos() token.Pos
	Referrers() *[]ssa.Instruction
}

// isImmediateFieldRead reports whether inst reads a value without retaining
// its address. allowRacyLoad also accepts atomicbitops.RacyLoad.
func isImmediateFieldRead(inst almostInst, allowRacyLoad bool) bool {
	switch x := inst.(type) {
	case *ssa.Field:
		return true
	case *ssa.FieldAddr:
		refs := x.Referrers()
		if refs == nil || len(*refs) != 1 || x.Block() == nil {
			return false
		}
		// Use instruction order, not source positions: a retained address
		// may be loaded after an unlock, including on another control path.
		use := (*refs)[0]
		instrs := x.Block().Instrs
		i := slices.Index(instrs, ssa.Instruction(x))
		if i < 0 || i+1 >= len(instrs) || instrs[i+1] != use {
			return false
		}
		switch use := use.(type) {
		case *ssa.UnOp:
			return use.Op == token.MUL && use.X == x
		case *ssa.Call:
			call := use.Common()
			fn := call.StaticCallee()
			if !allowRacyLoad || fn == nil || len(call.Args) != 1 || call.Args[0] != x {
				return false
			}
			if origin := fn.Origin(); origin != nil {
				fn = origin
			}
			pkg := functionPackage(fn)
			return pkg != nil && pkg.Path() == "gvisor.dev/gvisor/pkg/atomicbitops" &&
				fn.Signature.Recv() != nil && fn.Name() == "RacyLoad"
		}
	}
	return false
}

// checkGuards checks the guards held.
//
// This also enforces atomicity constraints for fields that must be accessed
// atomically. The parameter isWrite indicates whether this field is used
// downstream for a write operation.
func (pc *passContext) checkGuards(inst almostInst, value, from ssa.Value, accessObj types.Object, ls *lockState, isWrite bool) {
	var (
		lgf         lockGuardFacts
		guardsFound int
		// guardsResolved contains canonical keys for declared guards,
		// regardless of whether they are held in the required mode.
		guardsResolved = make(map[string]struct{})
		// guardsHeld maps resolved names to exclusive (true) or shared (false).
		guardsHeld = make(map[string]bool)
	)

	// Load the facts for the object accessed.
	pc.importLockGuardFacts(accessObj, &lgf)
	if lgf.ReadAny && lgf.AtomicDisposition == atomicDisallow {
		// Unlike the optimistic isWrite check, alternative reader guards
		// must not admit an address used for mutation or escaping aliases.
		isWrite = isWrite || !isImmediateFieldRead(inst, false /* allowRacyLoad */)
	}
	pc.applyTypeAliases(ls, from)

	// Check guards held.
	for guardName, fgr := range lgf.GuardedBy {
		guardsFound++
		r := fgr.resolveField(pc, ls, from)
		if !r.valid() {
			// See above; this cannot be forced.
			pc.maybeFail(inst.Pos(), "field %s cannot be resolved", guardName)
			continue
		}
		s, ok := ls.isHeld(r, isWrite)
		guardsResolved[s] = struct{}{}
		if ok {
			_, exclusive := ls.isHeld(r, true)
			guardsHeld[s] = exclusive
			continue
		}
		if _, ok := pc.forced[pc.positionKey(inst.Pos())]; ok {
			// Mark this as locked, since it has been forced. All
			// forces are treated as an exclusive lock.
			s, _ := ls.lockField(r, true /* exclusive */)
			guardsHeld[s] = true
			continue
		}
		// Note that we may allow this if the disposition is atomic,
		// and we are allowing atomic reads only. This will fall into
		// the atomic disposition check below, which asserts that the
		// access is atomic. Further, len(guardsHeld) < guardsFound
		// will be true for this case, so we require it to be
		// read-only.
		if lgf.AtomicDisposition != atomicRequired && (!lgf.ReadAny || isWrite) {
			// There is no force key, no atomic access and no lock held.
			pc.maybeFail(inst.Pos(), "invalid field access, %s (%s) must be locked when accessing %s (locks: %s)", guardName, s, accessObj.Name(), ls.String())
		}
	}

	if lgf.ReadAny && lgf.AtomicDisposition == atomicDisallow && !isWrite && len(guardsHeld) == 0 {
		guards := strings.Join(slices.Sorted(maps.Keys(lgf.GuardedBy)), ", ")
		pc.maybeFail(inst.Pos(), "invalid field access, at least one of %s must be locked when reading %s (locks: %s)", guards, accessObj.Name(), ls.String())
	}

	// Check the atomic access for this field.
	switch lgf.AtomicDisposition {
	case atomicRequired:
		// Check that this is used safely as an input.
		ar := readWriteAtomic
		if guardsFound > 0 {
			if len(guardsHeld) < guardsFound {
				ar = readOnlyAtomic
			} else {
				ar = mixedAtomic
				for _, exclusive := range guardsHeld {
					if !exclusive {
						ar = readOnlyMixedAtomic
						break
					}
				}
			}
		}
		if ar == readOnlyAtomic && lgf.ReadAny && len(guardsHeld) > 0 && isImmediateFieldRead(inst, true /* allowRacyLoad */) {
			// Permit only an immediate non-atomic read under an alternative
			// guard. Writes still need every guard held exclusively.
			ar = readOnlyMixedAtomic
		}
		if refs := inst.Referrers(); refs != nil {
			for _, otherInst := range *refs {
				pc.checkAtomicCall(otherInst, value, ar)
			}
		}
		// Check that this is not otherwise written non-atomically,
		// even if we do hold all the locks.
		if isWrite {
			pc.maybeFail(inst.Pos(), "non-atomic write of field %s, writes must still be atomic with locks held (locks: %s)", accessObj.Name(), ls.String())
		}
	case atomicDisallow:
		// If atomic analysis is not enabled, skip.
		if !enableAtomic {
			break
		}
		// Check that this is *not* used atomically.
		if refs := inst.Referrers(); refs != nil {
			for _, otherInst := range *refs {
				pc.checkAtomicCall(otherInst, value, nonAtomic)
			}
		}
	}

	// Check inferred locks.
	if accessObj.Pkg() == pc.pass.Pkg {
		oo := pc.observationsFor(accessObj)
		oo.total++
		for s, info := range ls.lockedMutexes {
			// Is this an object for which we have facts? If there
			// is no ability to name this object, then we don't
			// bother with any inference. We also ignore any self
			// references (e.g. accessing a mutex while you are
			// holding that exact mutex).
			if info.object == nil || accessObj == info.object {
				continue
			}
			// Do not infer a guard already declared for this access.
			if _, ok := guardsResolved[s]; ok {
				continue
			}
			// Is this a global? Record directly.
			if _, ok := from.(*ssa.Global); ok {
				oo.counts[info.object]++
				continue
			}
			// Is the object a sibling to the accessObj? We need to
			// check all fields and see if they match. We accept
			// only siblings and globals for this recommendation.
			structType, ok := resolveStruct(from.Type())
			if !ok {
				continue
			}
			for i := 0; i < structType.NumFields(); i++ {
				if fieldObj := structType.Field(i); fieldObj == info.object {
					// Add to the maybe list.
					oo.counts[info.object]++
				}
			}
		}
	}
}

// checkFieldAccess checks the validity of a field access.
func (pc *passContext) checkFieldAccess(inst ssa.Value, structObj ssa.Value, field int, ls *lockState, isWrite bool) {
	fieldObj, _ := findField(structObj.Type(), field)
	pc.checkGuards(inst, inst, structObj, fieldObj, ls, isWrite)
}

// globalAccess exposes a global's consuming instruction to atomic checks.
type globalAccess struct {
	ssa.Instruction
	checkAtomic bool
}

// Referrers implements almostInst.Referrers.
func (a globalAccess) Referrers() *[]ssa.Instruction {
	if !a.checkAtomic {
		return nil
	}
	return &[]ssa.Instruction{a.Instruction}
}

// checkGlobalAccess checks the validity of a global access.
func (pc *passContext) checkGlobalAccess(inst ssa.Instruction, g *ssa.Global, ls *lockState, isWrite bool) {
	pc.checkGuards(globalAccess{
		Instruction: inst,
		// Direct writes are diagnosed separately by checkGuards.
		checkAtomic: !isWrite,
	}, g, g, g.Object(), ls, isWrite)
}

func (pc *passContext) checkCall(call callCommon, ls *lockState) {
	// See: https://godoc.org/golang.org/x/tools/go/ssa#CallCommon
	//
	// "invoke" mode: Method is non-nil, and Value is the underlying value.
	if fn := call.Common().Method; fn != nil {
		var nlff lockFunctionFacts
		pc.importLockFunctionFacts(fn, &nlff)
		pc.checkFunctionCall(call, fn, &nlff, ls)
		return
	}

	// "call" mode: when Method is nil (!IsInvoke), a CallCommon represents an ordinary
	//  function call of the value in Value, which may be a *Builtin, a *Function or any
	//  other value of kind 'func'.
	//
	// 	Value may be one of:
	// (a) a *Function, indicating a statically dispatched call
	// to a package-level function, an anonymous function, or
	// a method of a named type.
	//
	// (b) a *MakeClosure, indicating an immediately applied
	// function literal with free variables.
	//
	// (c) a *Builtin, indicating a statically dispatched call
	// to a built-in function.
	//
	// (d) any other value, indicating a dynamically dispatched
	//     function call.
	switch fn := call.Common().Value.(type) {
	case *ssa.Function:
		var nlff lockFunctionFacts
		if obj := fn.Object(); obj != nil {
			tf := obj.(*types.Func)
			pc.importLockFunctionFacts(tf, &nlff)
			pc.checkFunctionCall(call, tf, &nlff, ls)
		} else {
			// Anonymous functions have no facts, and cannot be
			// annotated.  We don't check for violations using the
			// function facts, since they cannot exist. Instead, we
			// do a fresh analysis using the current lock state.
			ls.returnFrom(pc.checkFunction(call, fn, &nlff, ls, true /* force */))
		}
	case *ssa.MakeClosure:
		// Note that creating and then invoking closures locally is
		// allowed, but analysis of passing closures is done when
		// checking individual instructions.
		pc.checkClosure(call, fn, ls)
	default:
		return
	}
}

// postFunctionCallUpdate updates all conditions.
func (pc *passContext) postFunctionCallUpdate(call callCommon, lff *lockFunctionFacts, ls *lockState) {
	// Release all locks not still held.
	for fieldName, fg := range lff.HeldOnEntry {
		exit, retained := lff.HeldOnExit[fieldName]
		if retained && fg.Exclusive == exit.Exclusive {
			continue
		}
		r := fg.Resolver.resolveCall(pc, ls, call.Common().Args, call.Value())
		if !r.valid() {
			// See above: this cannot be forced.
			pc.maybeFail(call.Pos(), "field %s cannot be resolved", fieldName)
			continue
		}
		if retained {
			ls.downgradeField(r)
			continue
		}
		if s, ok := ls.unlockField(r, fg.Exclusive); !ok {
			if _, ok := pc.forced[pc.positionKey(call.Pos())]; !ok {
				pc.maybeFail(call.Pos(), "attempt to release %s (%s), but not held (locks: %s)", fieldName, s, ls.String())
			}
		}
	}

	// Update all held locks if acquired.
	for fieldName, fg := range lff.HeldOnExit {
		if _, ok := lff.HeldOnEntry[fieldName]; ok {
			continue
		}
		// Acquire the lock per the annotation.
		r := fg.Resolver.resolveCall(pc, ls, call.Common().Args, call.Value())
		if !r.valid() {
			pc.maybeFail(call.Pos(), "field %s cannot be resolved", fieldName)
			continue
		}
		if s, ok := ls.lockField(r, fg.Exclusive); !ok {
			if _, ok := pc.forced[pc.positionKey(call.Pos())]; !ok {
				pc.maybeFail(call.Pos(), "attempt to acquire %s (%s), but already held (locks: %s)", fieldName, s, ls.String())
			}
		}
	}
}

// exclusiveStr returns a string describing exclusive requirements.
func exclusiveStr(exclusive bool) string {
	if exclusive {
		return "exclusively"
	}
	return "non-exclusively"
}

// immediateBranchCall returns the call whose result directly controls branch.
// Intervening instructions can change the state of any acquired locks.
func immediateBranchCall(branch *ssa.If) (call *ssa.Call, index int, negated bool) {
	instrs := branch.Block().Instrs
	prev := len(instrs) - 2
	if prev < 0 {
		return nil, 0, false
	}
	cond := branch.Cond
	if not, ok := cond.(*ssa.UnOp); ok && not.Op == token.NOT && instrs[prev] == not {
		cond = not.X
		prev--
		negated = true
	}
	if comparison, ok := cond.(*ssa.BinOp); ok && prev >= 0 && instrs[prev] == comparison && (comparison.Op == token.EQL || comparison.Op == token.NEQ) {
		switch {
		case isNilConstant(comparison.Y):
			cond = comparison.X
		case isNilConstant(comparison.X):
			cond = comparison.Y
		default:
			return nil, 0, false
		}
		prev--
		negated = negated != (comparison.Op == token.NEQ)
		if load, ok := cond.(*ssa.UnOp); ok && load.Op == token.MUL && prev > 0 && instrs[prev] == load {
			store, ok := instrs[prev-1].(*ssa.Store)
			if ok && store.Addr == load.X && localAddress(load.X, make(map[ssa.Value]struct{})) {
				cond = store.Val
				prev--
			}
		}
		if extract, ok := cond.(*ssa.Extract); ok {
			cond, index = extract.Tuple, extract.Index
			// Captured results can be stored in a local before the branch.
			// Permit only materialization of the call's own results.
			for prev >= 0 && materializesResult(instrs[prev], cond) {
				prev--
			}
		}
	}
	if call, ok := cond.(*ssa.Call); ok && prev >= 0 && instrs[prev] == call {
		return call, index, negated
	}
	return nil, 0, false
}

func materializesResult(inst ssa.Instruction, tuple ssa.Value) bool {
	switch x := inst.(type) {
	case *ssa.Extract:
		return x.Tuple == tuple
	case *ssa.Alloc, *ssa.DebugRef:
		return true
	case *ssa.Store:
		result, ok := x.Val.(*ssa.Extract)
		if !ok || result.Tuple != tuple {
			return false
		}
		local, ok := x.Addr.(*ssa.Alloc)
		if !ok {
			return false
		}
		if localAddress(local, make(map[ssa.Value]struct{})) {
			return true
		}
		if local.Block() != x.Block() {
			return false
		}
		// An initially unused slot cannot alias a lock affected by the call.
		for _, earlier := range x.Block().Instrs {
			if earlier == x {
				return true
			}
			if _, debug := earlier.(*ssa.DebugRef); debug {
				continue
			}
			for _, operand := range earlier.Operands(nil) {
				if operand != nil && *operand == local {
					return false
				}
			}
		}
	}
	return false
}

func isNilConstant(value ssa.Value) bool {
	c, ok := value.(*ssa.Const)
	return ok && c.IsNil()
}

// nilErrorValue recognizes error returns whose interface nilness is known.
func nilErrorValue(value ssa.Value) (isNil, known bool) {
	switch v := value.(type) {
	case *ssa.Const:
		return v.IsNil(), true
	case *ssa.MakeInterface:
		// A typed nil stored in an interface is a non-nil error.
		return false, true
	case *ssa.ChangeInterface:
		return nilErrorValue(v.X)
	default:
		return false, false
	}
}

// directFunction resolves a call whose SSA operands match its declaration.
// Bound method closures and adapters can use a different receiver.
func directFunction(call *ssa.Call) *types.Func {
	callee, ok := call.Common().Value.(*ssa.Function)
	if !ok {
		return nil
	}
	fn, ok := callee.Object().(*types.Func)
	if !ok {
		return nil
	}
	recv, declared := callee.Signature.Recv(), fn.Signature().Recv()
	if (recv == nil) != (declared == nil) || recv != nil && !types.Identical(recv.Type(), declared.Type()) {
		return nil
	}
	return fn
}

// checkFunctionCall checks preconditions for function calls, and tracks the
// lock state by recording relevant calls to sync functions. Atomic field
// referrers are checked by checkFieldAccess using the lock state at the field
// access, not at a later use of a retained field address. Direct global atomic
// operations are checked at their consuming instructions.
func (pc *passContext) checkFunctionCall(call callCommon, fn *types.Func, lff *lockFunctionFacts, ls *lockState) {
	// Extract the "receiver" properly.
	var args []ssa.Value
	if call.Common().Method != nil {
		// This is an interface dispatch for sync.Locker.
		args = append([]ssa.Value{call.Common().Value}, call.Common().Args...)
	} else {
		// This matches the signature for the relevant
		// sync.Lock/sync.Unlock functions below.
		args = call.Common().Args
	}

	callPos := call.Pos()
	posKey := pc.positionKey(callPos)
	_, forced := pc.forced[posKey]
	callValue := call.Value()
	if len(lff.TryAcquires) != 0 {
		handled := false
		if c, ok := call.(*ssa.Call); ok && directFunction(c) == fn {
			instrs := c.Block().Instrs
			if branch, ok := instrs[len(instrs)-1].(*ssa.If); ok {
				branchCall, resultIndex, _ := immediateBranchCall(branch)
				handled = branchCall == c && resultIndex == lff.TryResult.Index
			}
		}
		if !handled {
			pc.maybeFail(callPos, "try-acquire result of %s must control an immediate branch", fn.Name())
		}
	}
	resolve := func(fg functionGuardInfo) resolvedValue {
		return fg.Resolver.resolveCall(pc, ls, args, callValue)
	}
	for _, arg := range args {
		pc.applyTypeAliases(ls, arg)
	}

	// Check that excluded locks are not held on entry.
	for fieldName, fg := range lff.ExcludedOnEntry {
		r := resolve(fg)
		if !r.valid() {
			pc.maybeFail(callPos, "field %s cannot be resolved", fieldName)
			continue
		}
		if s, ok := ls.isHeld(r, fg.Exclusive); ok {
			if !forced {
				if fg.Exclusive {
					pc.maybeFail(callPos, "must not hold %s exclusively (%s) to call %s, but held (locks: %s)", fieldName, s, fn.Name(), ls.String())
				} else {
					pc.maybeFail(callPos, "must not hold %s (%s) to call %s, but held (locks: %s)", fieldName, s, fn.Name(), ls.String())
				}
			}
		}
	}

	// Check all guards required are held.
	for fieldName, fg := range lff.HeldOnEntry {
		r := resolve(fg)
		if !r.valid() {
			pc.maybeFail(callPos, "field %s cannot be resolved", fieldName)
			continue
		}
		if s, ok := ls.isHeld(r, fg.Exclusive); !ok {
			if !forced {
				pc.maybeFail(callPos, "must hold %s %s (%s) to call %s, but not held (locks: %s)", fieldName, exclusiveStr(fg.Exclusive), s, fn.Name(), ls.String())
			} else {
				// Force the lock to be acquired.
				ls.lockField(r, fg.Exclusive)
			}
		}
	}

	// Update all lock state accordingly.
	pc.postFunctionCallUpdate(call, lff, ls)
	if len(lff.HeldOnEntry) != 0 || len(lff.HeldOnExit) != 0 {
		return
	}

	// Check if it's a method dispatch for something in the sync package.
	// See: https://godoc.org/golang.org/x/tools/go/ssa#Function

	if (lockerRE.MatchString(fn.FullName()) || mutexRE.MatchString(fn.FullName())) && len(args) > 0 {
		rv := makeResolvedValue(args[0], nil)
		isExclusive := false
		switch fn.Name() {
		case "Lock", "NestedLock":
			isExclusive = true
			fallthrough
		case "RLock", "NestedRLock":
			if s, ok := ls.lockField(rv, isExclusive); !ok {
				if !forced {
					// Double locking a mutex that is already locked.
					pc.maybeFail(callPos, "%s already locked (locks: %s)", s, ls.String())
				}
			}
		case "Unlock", "NestedUnlock":
			isExclusive = true
			fallthrough
		case "RUnlock", "NestedRUnlock":
			if s, ok := ls.unlockField(rv, isExclusive); !ok {
				if !forced {
					// Unlocking something that is already unlocked.
					pc.maybeFail(callPos, "%s already unlocked or locked differently (locks: %s)", s, ls.String())
				}
			}
		case "DowngradeLock":
			if s, ok := ls.downgradeField(rv); !ok {
				if !forced {
					// Downgrading something that may not be downgraded.
					pc.maybeFail(callPos, "%s already unlocked or not exclusive (locks: %s)", s, ls.String())
				}
			}
		}
	}
}

// checkClosure forks the lock state, and creates a binding for the FreeVars of
// the closure. This allows the analysis to resolve the closure.
func (pc *passContext) checkClosure(call callCommon, fn *ssa.MakeClosure, ls *lockState) {
	clls := ls.fork()
	clfn := fn.Fn.(*ssa.Function)
	for i, fv := range clfn.FreeVars {
		clls.bind(fv, fn.Bindings[i])
	}

	// Note that this is *not* a call to check function call, which checks
	// against the function preconditions. Instead, this does a fresh
	// analysis of the function from source code with a different state.
	var nlff lockFunctionFacts
	ls.returnFrom(pc.checkFunction(call, clfn, &nlff, clls, true /* force */))
}

// directInvocation distinguishes calling a function from passing it to a call.
// Only synchronous calls and defers inherit the lock state at execution.
func directInvocation(inst ssa.Instruction, fn ssa.Value) bool {
	switch x := inst.(type) {
	case *ssa.Call:
		return x.Common().Value == fn
	case *ssa.Defer:
		return x.Common().Value == fn
	default:
		return false
	}
}

// checkEscapedFunction checks a function without borrowing its caller's locks,
// even if an earlier inline invocation already analyzed it with those locks.
func (pc *passContext) checkEscapedFunction(fn *ssa.Function) {
	if _, ok := pc.escapedFunctions[fn]; ok {
		return
	}
	pc.escapedFunctions[fn] = struct{}{}
	var nlff lockFunctionFacts
	pc.checkFunction(nil, fn, &nlff, nil, true /* force */)
}

// freshAlloc indicates that v has been allocated within the local scope. There
// is no lock checking done on objects that are freshly allocated.
func freshAlloc(v ssa.Value) bool {
	switch x := v.(type) {
	case *ssa.Alloc:
		return true
	case *ssa.FieldAddr:
		return freshAlloc(x.X)
	case *ssa.Field:
		return freshAlloc(x.X)
	case *ssa.IndexAddr:
		return freshAlloc(x.X)
	case *ssa.Index:
		return freshAlloc(x.X)
	case *ssa.Convert:
		return freshAlloc(x.X)
	case *ssa.ChangeType:
		return freshAlloc(x.X)
	default:
		return false
	}
}

// isWrite indicates that this value is used as the addr field in a store.
//
// Note that this may still be used for a write. The return here is optimistic
// but sufficient for basic analysis.
func isWrite(v ssa.Value) bool {
	refs := v.Referrers()
	if refs == nil {
		return false
	}
	for _, ref := range *refs {
		if s, ok := ref.(*ssa.Store); ok && s.Addr == v {
			return true
		}
	}
	return false
}

// callCommon is an ssa.Value that also implements Common.
type callCommon interface {
	Pos() token.Pos
	Common() *ssa.CallCommon
	Value() *ssa.Call
}

// checkInstruction checks the legality the single instruction based on the
// current lockState.
func (pc *passContext) checkInstruction(inst ssa.Instruction, ls *lockState) (*ssa.Return, *lockState) {
	// Globals are values, not instructions. Check each use with the current
	// instruction's lock state.
	var stackLocal [16]*ssa.Value
	ops := inst.Operands(stackLocal[:])
	for _, v := range ops {
		if v == nil {
			continue
		}
		if fn, ok := (*v).(*ssa.Function); ok && fn.Object() == nil {
			// Capturing functions are handled by MakeClosure below.
			if _, closure := inst.(*ssa.MakeClosure); !closure && !directInvocation(inst, fn) {
				pc.checkEscapedFunction(fn)
			}
		}
		g, ok := (*v).(*ssa.Global)
		if !ok {
			continue
		}
		store, ok := inst.(*ssa.Store)
		isWrite := ok && store.Addr == g
		pc.checkGlobalAccess(inst, g, ls, isWrite)
	}

	// Process the instruction.
	switch x := inst.(type) {
	case *ssa.Store:
		// Record that this value is holding this other value. This is
		// because at the beginning of each ssa execution, there is a
		// series of assignments of parameter values to alloc objects.
		// This allows us to trace these back to the original
		// parameters as aliases above.
		//
		// Note that this may overwrite an existing value in the lock
		// state, but this is intentional.
		ls.store(x.Addr, x.Val)
	case *ssa.UnOp:
		if x.Op == token.MUL {
			ls.load(x)
		}
	case *ssa.Field:
		if !freshAlloc(x.X) {
			pc.checkFieldAccess(x, x.X, x.Field, ls, false)
		}
	case *ssa.FieldAddr:
		if !freshAlloc(x.X) {
			pc.checkFieldAccess(x, x.X, x.Field, ls, isWrite(x))
		}
	case *ssa.Call:
		pc.checkCall(x, ls)
	case *ssa.Defer:
		ls.pushDefer(x)
	case *ssa.RunDefers:
		for d := ls.popDefer(); d != nil; d = ls.popDefer() {
			pc.checkCall(d, ls)
		}
	case *ssa.MakeClosure:
		if refs := x.Referrers(); refs != nil {
			var (
				calls    int
				nonCalls int
			)
			for _, ref := range *refs {
				if directInvocation(ref, x) {
					calls++
				} else {
					nonCalls++
				}
			}
			if calls > 0 && nonCalls == 0 {
				return nil, nil
			}
		}
		// Analyze the closure without bindings. This means that we
		// assume no lock facts or have any existing lock state. Only
		// trivial closures are acceptable in this case.
		clfn := x.Fn.(*ssa.Function)
		pc.checkEscapedFunction(clfn)
	case *ssa.Return:
		return x, ls // Valid return state.
	}
	return nil, nil
}

// checkBasicBlock traverses the control flow graph starting at a set of given
// block and checks each instruction for allowed operations.
func (pc *passContext) checkBasicBlock(fn *ssa.Function, block *ssa.BasicBlock, lff *lockFunctionFacts, parent *lockState, seen map[*ssa.BasicBlock][]*lockState, rg map[*ssa.BasicBlock]struct{}, implicitPos token.Pos, inline bool) *lockState {
	// Preserve distinct lock states and pending defers. For matching states,
	// retain only value facts established on every incoming path. Enumerating
	// every combination of stored values would be exponential in branch count.
	var cached *lockState
	for _, oldLS := range seen[block] {
		if !oldLS.isCompatible(parent) || !slices.Equal(oldLS.defers, parent.defers) {
			continue
		}
		merged := oldLS.fork()
		merged.intersect(parent)
		if oldLS.equivalent(merged) {
			return nil
		}
		cached = oldLS
		parent = merged
		break
	}

	// Prevent recursion through changing lock states or pending defers. A
	// matching cached entry can be revisited when it loses value facts: each
	// such visit removes facts, so this converges even across loop backedges.
	if rg == nil {
		rg = make(map[*ssa.BasicBlock]struct{})
	}
	if _, ok := rg[block]; ok && cached == nil {
		return nil
	}
	if _, ok := rg[block]; !ok {
		rg[block] = struct{}{}
		defer func() { delete(rg, block) }()
	}

	// If the lock state is not compatible, then we need to do the
	// recursive analysis to ensure that it is still sane. For example, the
	// following is guaranteed to generate incompatible locking states:
	//
	//	if foo {
	//		mu.Lock()
	//	}
	//	other stuff ...
	//	if foo {
	//		mu.Unlock()
	//	}

	var (
		rv  *ssa.Return
		rls *lockState
	)

	// Analyze this block.
	if cached == nil {
		seen[block] = append(seen[block], parent.fork())
	} else {
		*cached = *parent.fork()
	}
	ls := parent.fork()
	for _, inst := range block.Instrs {
		if value, ok := inst.(ssa.Value); ok {
			if _, tracked := ls.conditions[value]; tracked {
				// A loop can evaluate the same comparison or call again.
				ls.modify()
				delete(ls.conditions, value)
			}
		}
		rv, rls = pc.checkInstruction(inst, ls)
		if rls != nil {
			// Inline calls transfer their locks back to the caller. Only
			// standalone analysis checks a function's exit contract.
			if inline {
				continue
			}
			rvPos := rv.Pos()
			if !rvPos.IsValid() {
				rvPos = implicitPos
			}
			if !rvPos.IsValid() {
				continue
			}
			_, forced := pc.forced[pc.positionKey(rvPos)]
			if !rv.Pos().IsValid() && fn.Syntax() != nil {
				// A closing-brace directive applies to the implicit return.
				_, onBrace := pc.forced[pc.positionKey(fn.Syntax().End()-1)]
				forced = forced || onBrace
			}
			failed := false
			if lff.BackingExit != nil {
				backing := lff.BackingExit.resolveStatic(pc, ls, fn, rv)
				if !backing.valid() {
					pc.maybeFail(rvPos, "backing lock cannot be resolved")
					failed = true
				} else if key, ok := rls.unlockField(backing, true /* exclusive */); !ok {
					pc.maybeFail(rvPos, "return without holding backing lock %s exclusively", key)
					failed = true
				}
			}
			if forced {
				for name, entry := range lff.HeldOnEntry {
					guard := entry.Resolver.resolveStatic(pc, ls, fn, rv)
					if !guard.valid() {
						continue
					}
					exit, retained := lff.HeldOnExit[name]
					if !retained {
						rls.unlockField(guard, entry.Exclusive)
					} else if entry.Exclusive && !exit.Exclusive {
						rls.downgradeField(guard)
					}
				}
			}
			if len(lff.TryAcquires) > 0 {
				for name, acquire := range lff.TryAcquires {
					value := rv.Results[lff.TryResult.Index]
					var result, known bool
					if lff.TryResult.MatchNil {
						result, known = nilErrorValue(ls.bound(value))
					} else {
						result, known = ls.booleanValue(value)
					}
					if !known {
						if !forced || lff.TryResult.MatchNil || acquire.Retained != nil {
							pc.maybeFail(rvPos, "cannot verify a try-acquire lock without a known result")
							failed = true
						}
						continue
					}
					if result != acquire.Success {
						continue
					}
					guard := acquire.Guard
					lock := guard.Resolver.resolveStatic(pc, ls, fn, rv)
					if !lock.valid() {
						pc.maybeFail(rvPos, "lock %s cannot be resolved", name)
						continue
					}
					// Match unconditional return states after accounting for
					// locks transferred by the conditional contract.
					if key, ok := rls.unlockField(lock, guard.Exclusive); !ok {
						if !forced {
							if lff.TryResult.MatchNil {
								pc.maybeFail(rvPos, "return nil error without holding lock %s (%s) %s", name, key, exclusiveStr(guard.Exclusive))
							} else {
								pc.maybeFail(rvPos, "return %t without holding lock %s (%s) %s", result, name, key, exclusiveStr(guard.Exclusive))
							}
							failed = true
						}
					}
					if acquire.Retained != nil {
						retained := acquire.Retained.resolveStatic(pc, ls, fn, rv)
						if !retained.valid() {
							pc.maybeFail(rvPos, "retained lock for %s cannot be resolved", name)
							failed = true
						} else if key, ok := rls.unlockField(retained, true /* exclusive */); !ok {
							pc.maybeFail(rvPos, "return %t without holding retained lock %s exclusively", result, key)
							failed = true
						}
					}
				}
			}
			// Validate held locks.
			for fieldName, fg := range lff.HeldOnExit {
				r := fg.Resolver.resolveStatic(pc, ls, fn, rv)
				if !r.valid() {
					// This cannot be forced, since we have no reference.
					pc.maybeFail(rvPos, "lock %s cannot be resolved", fieldName)
					continue
				}
				if entry, ok := lff.HeldOnEntry[fieldName]; ok && entry.Exclusive && !fg.Exclusive {
					if key, held := rls.isHeld(r, true /* exclusiveRequired */); held {
						pc.maybeFail(rvPos, "lock %s (%s) still held exclusively after downgrade", fieldName, key)
						failed = true
						continue
					}
				}
				if s, ok := rls.isHeld(r, fg.Exclusive); !ok {
					if !forced {
						pc.maybeFail(rvPos, "lock %s (%s) not held %s (locks: %s)", fieldName, s, exclusiveStr(fg.Exclusive), rls.String())
						failed = true
					} else {
						// Force the lock to be acquired.
						rls.lockField(r, fg.Exclusive)
					}
				}
			}
			// Check for other locks, but only if the above didn't trip.
			if !failed && rls.count() != len(lff.HeldOnExit) {
				pc.maybeFail(rvPos, "return with unexpected locks held (locks: %s)", rls.String())
			}
		}
	}

	// A known condition can rule out one successor. Track comparisons
	// and parameters so a later branch can use the same decision.
	var condition ssa.Value
	var value, known, negated bool
	var tryCall *ssa.Call
	var tryNegated bool
	var tryResultIndex int
	var conditional lockFunctionFacts
	if branch, ok := block.Instrs[len(block.Instrs)-1].(*ssa.If); ok {
		tryCall, tryResultIndex, tryNegated = immediateBranchCall(branch)
		if tryCall != nil {
			if fn := directFunction(tryCall); fn != nil {
				pc.importLockFunctionFacts(fn, &conditional)
			}
		}
		value, known = ls.booleanValue(branch.Cond)
		cond := ls.bound(branch.Cond)
		for {
			not, ok := cond.(*ssa.UnOp)
			if !ok || not.Op != token.NOT {
				break
			}
			cond = ls.bound(not.X)
			negated = !negated
		}
		switch cond.(type) {
		case *ssa.Parameter, *ssa.BinOp:
			condition = cond
		}
		if len(conditional.TryAcquires) != 0 && !conditional.TryResult.MatchNil {
			condition, negated = tryCall, tryNegated
		}
	}
	// Analyze all possible successors.
	for i, succ := range block.Succs {
		branchValue := i == 0
		if known && branchValue != value {
			continue
		}
		next := ls
		if !known && condition != nil {
			next = ls.fork()
			next.modify()
			next.conditions[condition] = branchValue != negated
		}
		result := branchValue != tryNegated
		for name, acquire := range conditional.TryAcquires {
			if tryResultIndex != conditional.TryResult.Index || result != acquire.Success {
				continue
			}
			guard := acquire.Guard
			lock := guard.Resolver.resolveCall(pc, ls, tryCall.Common().Args, tryCall)
			if !lock.valid() {
				pc.maybeFail(tryCall.Pos(), "lock %s cannot be resolved", name)
				continue
			}
			if next == ls {
				next = ls.fork()
			}
			if key, ok := next.lockField(lock, guard.Exclusive); !ok {
				if _, forced := pc.forced[pc.positionKey(tryCall.Pos())]; !forced {
					pc.maybeFail(tryCall.Pos(), "attempt to acquire %s (%s), but already held (locks: %s)", name, key, next.String())
				}
			}
		}
		// Collect possible return values, and make sure that the lock
		// state aligns with any return value that we may have found
		// above. Note that checkBasicBlock will recursively analyze
		// the lock state to ensure that Releases and Acquires are
		// respected.
		if pls := pc.checkBasicBlock(fn, succ, lff, next, seen, rg, implicitPos, inline); pls != nil {
			if rls != nil && !rls.hasSameLocks(pls) {
				if _, ok := pc.forced[pc.positionKey(fn.Pos())]; !ok {
					pc.maybeFail(fn.Pos(), "incompatible return states (first: %s, second: %s)", rls.String(), pls.String())
				}
			}
			if rls == nil {
				rls = pls.fork()
			} else {
				rls.intersect(pls)
			}
		}
	}
	return rls
}

// checkFunction checks a function invocation, typically starting with nil lockState.
func (pc *passContext) checkFunction(call callCommon, fn *ssa.Function, lff *lockFunctionFacts, parent *lockState, force bool) *lockState {
	defer func() {
		// Mark this function as checked. This is used by the top-level
		// loop to ensure that all anonymous functions are scanned, if
		// they are not explicitly invoked here. Note that this can
		// happen if the anonymous functions are e.g. passed only as
		// parameters or used to initialize some structure.
		pc.functions[fn] = struct{}{}
	}()
	if _, ok := pc.functions[fn]; !force && ok {
		// This function has already been analyzed at least once.
		// That's all we permit for each function, although this may
		// cause some anonymous functions to be analyzed in only one
		// context.
		return nil
	}

	// If no return value is provided, then synthesize one. This is used
	// below only to check against the locks preconditions, which may
	// include return values.
	if call == nil {
		call = &ssa.Call{Call: ssa.CallCommon{Value: fn}}
	}

	// Initialize ls with any preconditions that require locks to be held
	// for the method to be invoked. Note that in the overwhelming majority
	// of cases, parent will be nil. However, in the case of closures and
	// anonymous functions, we may start with a non-nil lock state.
	ls := parent.fork()
	// A callee executes its own defers, not those pending in its caller.
	ls.defers = nil
	if parent != nil {
		for i, arg := range call.Common().Args {
			ls.bind(fn.Params[i], arg)
		}
	}
	for _, param := range fn.Params {
		pc.applyTypeAliases(ls, param)
	}
	for _, fv := range fn.FreeVars {
		pc.applyTypeAliases(ls, fv)
	}
	if lff.BackingEntry != nil {
		backing := lff.BackingEntry.resolveStatic(pc, ls, fn, call.Value())
		if !backing.valid() {
			pc.maybeFail(fn.Pos(), "backing lock cannot be resolved")
		} else {
			ls.lockField(backing, true /* exclusive */)
		}
	}

	for fieldName, fg := range lff.HeldOnEntry {
		// The first is the method object itself so we skip that when looking
		// for receiver/function parameters.
		r := fg.Resolver.resolveStatic(pc, ls, fn, call.Value())
		if !r.valid() {
			// See above: this cannot be forced.
			pc.maybeFail(fn.Pos(), "lock %s cannot be resolved", fieldName)
			continue
		}
		if s, ok := ls.lockField(r, fg.Exclusive); !ok {
			// This can only happen if the same value is declared
			// multiple times, and should be caught by the earlier
			// fact scanning. Keep it here as a sanity check.
			pc.maybeFail(fn.Pos(), "lock %s (%s) acquired multiple times or differently (locks: %s)", fieldName, s, ls.String())
		}
	}

	// Scan the blocks.
	seen := make(map[*ssa.BasicBlock][]*lockState)
	var result *lockState
	if len(fn.Blocks) > 0 {
		result = pc.checkBasicBlock(fn, fn.Blocks[0], lff, ls, seen, nil, fn.Pos(), parent != nil)
	}

	// Scan the recover block. Locks are not tracked across a panic.
	if fn.Recover != nil {
		pc.checkBasicBlock(fn, fn.Recover, lff, ls, seen, nil, token.NoPos, parent != nil)
	}
	return result
}

// checkInferred checks for any inferred lock annotations.
func (pc *passContext) checkInferred() {
	for obj, oo := range pc.observations {
		var lgf lockGuardFacts
		pc.importLockGuardFacts(obj, &lgf)
		if lgf.AtomicDisposition == atomicIgnore {
			continue
		}
		for other, count := range oo.counts {
			// Do not suggest an annotation that is already present.
			if _, ok := lgf.GuardedBy[other.Name()]; ok {
				continue
			}
			// Check to see if this field is used with a given lock
			// held above the threshold. If yes, provide a helpful
			// hint that this may something you wish to annotate.
			if usage := float64(count) / float64(oo.total); usage >= inferredThreshold {
				pc.maybeFail(obj.Pos(), "may require checklocks annotation for %s, used with lock held %2.0f%% of the time", other.Name(), usage*100)
			}
		}
	}
}
