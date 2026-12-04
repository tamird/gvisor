package tests

import (
	"reflect"
	"testing"
)

func TestQualificationMapInventory(t *testing.T) {
	allMapPrimitives := []any{true, int(1), int8(1), int16(1), int32(1), int64(1), uint(1), uintptr(1), uint8(1), uint16(1), uint32(1), uint64(1), "", registeredMapStruct{}}
	allMapKeys := flatten(allMapPrimitives, pointersTo(allMapPrimitives))
	oldValues := flatten(allMapPrimitives, pointersTo(allMapPrimitives), interfacesTo(allMapPrimitives))
	for _, maps := range [][]any{mapFixtures(false), mapFixtures(true)} {
		current := make(map[reflect.Type]any, len(maps))
		for _, obj := range maps {
			current[reflect.TypeOf(obj)] = obj
		}
		if len(current) != len(maps) || len(maps) != 812 {
			t.Fatalf("got %d distinct types in %d fixtures, want 812", len(current), len(maps))
		}
		for _, key := range allMapKeys {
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
