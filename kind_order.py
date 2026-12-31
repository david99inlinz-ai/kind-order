import argparse
from collections import defaultdict
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import sys


RANGES = {"LESS_THAN", "LESS_THAN_OR_EQUAL", "GREATER_THAN", "GREATER_THAN_OR_EQUAL"}
NEGATIVE = {"NOT_EQUAL", "NOT_IN"}
OPERATORS = RANGES | NEGATIVE | {"EQUAL", "IN"}


def fields(obj, required, optional, where):
    if type(obj) is not dict or not required <= obj.keys() or not obj.keys() <= required | optional:
        raise ValueError(f"{where}: unexpected or missing fields")


def array(value, where):
    if type(value) is not list:
        raise ValueError(f"{where}: expected an array")
    return value


def name(value, where):
    if type(value) is not str or not value:
        raise ValueError(f"{where}: expected a nonempty name")
    return value


def property_name(reference):
    fields(reference, {"name"}, set(), "property")
    value = name(reference["name"], "property")
    if value == "__key__" or "." in value:
        raise ValueError("key and nested property references are outside this subset")
    return value


def decode(value, where, *, allow_array=True, entity=False):
    if type(value) is not dict:
        raise ValueError(f"{where}: expected a typed Value object")
    payload = set(value)
    if entity:
        payload.discard("excludeFromIndexes")
    if len(payload) != 1:
        raise ValueError(f"{where}: expected exactly one value type")
    kind = next(iter(payload))
    raw = value[kind]
    excluded = value.get("excludeFromIndexes", False)
    if type(excluded) is not bool:
        raise ValueError(f"{where}: excludeFromIndexes must be boolean")
    if kind == "arrayValue" and allow_array:
        fields(raw, set(), {"values"}, where+".arrayValue")
        values = []
        for item in array(raw.get("values", []), where+".values"):
            values.extend(decode(item, where, allow_array=False, entity=entity))
        return [] if excluded else values
    if kind == "nullValue" and (raw is None or raw == "NULL_VALUE"):
        atom = (0, 0)
    elif kind == "integerValue" and type(raw) is str and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,18})", raw):
        number = int(raw)
        if not -(2**63) <= number < 2**63:
            raise ValueError(f"{where}: integerValue outside int64 range")
        atom = (1, number)
    elif kind == "booleanValue" and type(raw) is bool:
        atom = (2, raw)
    elif kind == "doubleValue" and type(raw) in (float,int):
        try:
            number = float(raw)
        except OverflowError as exc:
            raise ValueError(f"{where}: doubleValue must be finite") from exc
        if not math.isfinite(number):
            raise ValueError(f"{where}: doubleValue must be finite")
        atom = (3, number)
    elif kind == "stringValue" and type(raw) is str:
        atom = (4, raw)
    else:
        raise ValueError(f"{where}: unsupported value type or invalid payload")
    return [] if excluded else [atom]


def filters(node):
    if type(node) is dict and "compositeFilter" in node:
        fields(node, {"compositeFilter"}, set(), "filter")
        group = node["compositeFilter"]
        fields(group, {"op","filters"}, set(), "compositeFilter")
        children = array(group["filters"], "compositeFilter.filters")
        if group["op"] != "AND" or not children:
            raise ValueError("only nonempty AND composite filters are supported")
        for child in children:
            yield from filters(child)
    else:
        fields(node, {"propertyFilter"}, set(), "filter")
        leaf = node["propertyFilter"]
        fields(leaf, {"property","op","value"}, set(),"propertyFilter")
        prop = property_name(leaf["property"])
        op = leaf["op"]
        if type(op) is not str or op not in OPERATORS:
            raise ValueError("unsupported property filter operator")
        value = leaf["value"]
        if op in ("IN", "NOT_IN"):
            if type(value) is not dict or set(value) != {"arrayValue"}:
                raise ValueError(f"{op} requires an arrayValue operand")
            atoms = decode(value,"filter.value")
            if not 1 <= len(atoms) <= (10 if op == "NOT_IN" else 30):
                raise ValueError(f"{op} operand count outside supported range")
        else:
            atoms = decode(value,"filter.value",allow_array=False)
        if op in NEGATIVE and any(a[0] == 0 for a in atoms):
            raise ValueError("negative filters with a null comparison operand are unsupported")
        yield prop, op, tuple(atoms)


def query_plan(query):
    fields(query, {"kind"}, {"filter","order","offset","limit"}, "query")
    kinds = array(query["kind"], "query.kind")
    if len(kinds) != 1:
        raise ValueError("expected exactly one query kind")
    fields(kinds[0], {"name"}, set(), "kind")
    kind = name(kinds[0]["name"], "kind")
    by_property = defaultdict(list)
    equality = set()
    comparisons = set()
    negative = 0
    membership = 0
    has_not_in = False
    for prop, op, operands in filters(query["filter"]) if "filter" in query else ():
        by_property[prop].append((op,operands))
        if op == "EQUAL":
            equality.add(prop)
        if op in RANGES | NEGATIVE:
            comparisons.add(prop)
        negative += int(op in NEGATIVE)
        membership += int(op == "IN")
        has_not_in |= op == "NOT_IN"
    if len(comparisons) > 1 or negative > 1 or (has_not_in and membership) or membership > 1:
        raise ValueError("unsupported combination of comparison or membership filters")
    order = []
    seen = set()
    for item in array(query.get("order", []), "order"):
        fields(item, {"property"}, {"direction"}, "order entry")
        prop = property_name(item["property"])
        direction = item.get("direction", "ASCENDING")
        if direction not in ("ASCENDING","DESCENDING") or prop in seen:
            raise ValueError("invalid direction or repeated order property")
        seen.add(prop)
        if prop not in equality:
            order.append((prop,direction == "DESCENDING"))
    if order and comparisons - equality and order[0][0] not in comparisons:
        raise ValueError("the comparison property must lead the effective order")
    for field in ("offset","limit"):
        if field in query and (type(query[field]) is not int or not 0 <= query[field] < 2**31):
            raise ValueError(f"{field}: expected a nonnegative int32")
    return kind, by_property, order, query.get("offset",0), query.get("limit")


def eligible(values, conditions):
    remaining = values
    for op, operands in conditions:
        first = operands[0]
        if op == "EQUAL":
            if first not in values:
                return []
        elif op in NEGATIVE:
            if any(value in operands for value in values):
                return []
        elif op == "IN":
            remaining = [value for value in remaining if value in operands]
        elif op == "LESS_THAN":
            remaining = [value for value in remaining if value < first]
        elif op == "LESS_THAN_OR_EQUAL":
            remaining = [value for value in remaining if value <= first]
        elif op == "GREATER_THAN":
            remaining = [value for value in remaining if value > first]
        elif op == "GREATER_THAN_OR_EQUAL":
            remaining = [value for value in remaining if value >= first]
    return remaining


def run_query(document):
    fields(document, {"entities","query"}, set(),"document")
    kind, conditions, order, offset, limit = query_plan(document["query"])
    selected = []
    keys = set()
    for entity in array(document["entities"],"entities"):
        fields(entity, {"key"}, {"properties"}, "entity")
        fields(entity["key"], {"path"}, set(), "key")
        path = array(entity["key"]["path"], "key.path")
        if len(path) != 1:
            raise ValueError("only single-element root keys are supported")
        fields(path[0], {"kind","name"}, set(), "path element")
        key = (name(path[0]["kind"],"key.kind"),name(path[0]["name"],"key.name"))
        if key in keys:
            raise ValueError("duplicate entity key")
        keys.add(key)
        props = entity.get("properties",{})
        if type(props) is not dict:
            raise ValueError("entity.properties must be an object")
        indexed = {}
        for prop, value in props.items():
            name(prop, "property name")
            indexed[prop] = decode(value, "entity property", entity=True)
        if key[0] != kind:
            continue
        for prop, tests in conditions.items():
            indexed[prop] = eligible(indexed.get(prop,[]),tests)
            if not indexed[prop]:
                break
        else:
            if all(indexed.get(prop) for prop,_ in order):
                order_keys = [(max if desc else min)(indexed[prop]) for prop, desc in order]
                selected.append((key, order_keys, entity))
    if order:
        selected.sort(key=lambda item:item[0])
        for i in reversed(range(len(order))):
            selected.sort(key=lambda item:item[1][i],reverse=order[i][1])
    total = len(selected)
    window = selected[offset: None if limit is None else offset+limit]
    return {"total":total, "entities":[deepcopy(item[2]) for item in window]}


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def main(argv=None):
    p = argparse.ArgumentParser(description="Evaluate a local subset of Datastore RunQuery on UTF-8 JSON.")
    p.add_argument("input",nargs="?",default="-",help="JSON file or - for stdin")
    args = p.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read() if args.input == "-" else Path(args.input).read_bytes()
        doc = json.loads(raw.decode("utf-8-sig"),object_pairs_hook=unique_keys)
        print(json.dumps(run_query(doc),ensure_ascii=True,allow_nan=False))
    except (OSError,ValueError,RecursionError) as error:
        p.exit(2,f"kind-order: {error}\n")


if __name__ == "__main__":
    main()
