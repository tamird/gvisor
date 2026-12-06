// Copyright 2019 The gVisor Authors.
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

// Package checklayout checks struct field alignment while preserving the
// layout of types annotated for stateify.
package checklayout

import (
	"go/ast"
	"go/token"
	"go/types"

	"golang.org/x/tools/go/analysis"
	"golang.org/x/tools/go/analysis/passes/fieldalignment"
)

// Analyzer checks field alignment with gVisor's existing stateify layout policy.
var Analyzer = func() *analysis.Analyzer {
	analyzer := *fieldalignment.Analyzer
	analyzer.Run = run
	return &analyzer
}()

func run(pass *analysis.Pass) (any, error) {
	preserved := make(map[token.Pos]bool)
	for _, file := range pass.Files {
		// Match the declaration annotation consumed by go_stateify.
		for _, decl := range file.Decls {
			d, ok := decl.(*ast.GenDecl)
			if !ok || d.Tok != token.TYPE || d.Doc == nil {
				continue
			}
			for _, comment := range d.Doc.List {
				if comment.Text != "// +stateify savable" {
					continue
				}
				for _, spec := range d.Specs {
					if st, ok := spec.(*ast.TypeSpec).Type.(*ast.StructType); ok {
						preserved[st.Pos()] = true
					}
				}
			}
		}
		ast.Inspect(file, func(node ast.Node) bool {
			st, ok := node.(*ast.StructType)
			if !ok {
				return true
			}
			for _, field := range st.Fields.List {
				typ := pass.TypesInfo.TypeOf(field.Type)
				if typ == nil {
					continue
				}
				// Defined types with the same underlying type as structs.HostLayout
				// also mark a containing struct as using the host ABI.
				marker, ok := typ.Underlying().(*types.Struct)
				if !ok || marker.NumFields() != 1 || marker.Field(0).Name() != "_" {
					continue
				}
				if inner, ok := types.Unalias(marker.Field(0).Type()).(*types.Named); ok {
					obj := inner.Obj()
					if obj.Pkg() != nil && obj.Pkg().Path() == "structs" && obj.Name() == "hostLayout" {
						preserved[st.Pos()] = true
						break
					}
				}
			}
			return true
		})
	}
	filteredPass := *pass
	filteredPass.Report = func(d analysis.Diagnostic) {
		if !preserved[d.Pos] {
			pass.Report(d)
		}
	}
	return fieldalignment.Analyzer.Run(&filteredPass)
}
