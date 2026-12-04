package tests

import (
	"reflect"
	"testing"
)

func TestQualificationMapInventory(t *testing.T) {
	oldValues := flatten(allMapPrimitives, pointersTo(allMapPrimitives), interfacesTo(allMapPrimitives))
	for _, maps := range [][]any{emptyMaps, fullMaps} {
		current := make(map[reflect.Type]any, len(maps))
		for _, obj := range maps {
			current[reflect.TypeOf(obj)] = obj
		}
		if len(current) != len(maps) || len(maps) != 812 {
			t.Fatalf("got %d distinct types in %d fixtures, want 812", len(current), len(maps))
		}
		for _, key := range flatten(allMapPrimitives, pointersTo(allMapPrimitives)) {
			for _, value := range oldValues {
				typ := reflect.MapOf(reflect.TypeOf(key), reflect.TypeOf(value))
				old := reflect.MakeMap(typ)
				if reflect.ValueOf(maps[0]).Len() == 1 {
					old.SetMapIndex(reflect.Zero(typ.Key()), reflect.Zero(typ.Elem()))
				}
				if !reflect.DeepEqual(current[typ], old.Interface()) {
					t.Fatalf("original fixture %v differs from retained fixture %v", old, current[typ])
				}
			}
		}
	}
}
