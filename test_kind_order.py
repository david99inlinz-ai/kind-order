import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest

from kind_order import run_query

ROOT = Path(__file__).parent
I = lambda n: {"integerValue":str(n)}
S = lambda s: {"stringValue":s}
A = lambda *values: {"arrayValue":{"values":list(values)}}


def entity(key, **props):
    return {"key":{"path":[{"kind":"Task","name":key}]},"properties":props}


def test_filter(prop, op, value):
    return {"propertyFilter":{"property":{"name":prop},"op":op,"value":value}}


def both(*args):
    return {"compositeFilter":{"op":"AND","filters":list(args)}}


def order(prop, reverse=False):
    return {"property":{"name":prop},"direction":"DESCENDING" if reverse else "ASCENDING"}


def query(rows, **options):
    return run_query({"entities":rows,"query":{"kind":[{"name":"Task"}],**options}})


def names(result):
    return [r["key"]["path"][0]["name"] for r in result["entities"]]


class Tests(unittest.TestCase):
    def test_report_and_pagination(self):
        doc=json.loads((ROOT/"examples/tasks.json").read_bytes())
        self.assertEqual((run_query(doc)["total"],names(run_query(doc))),(2,["B"]))
        doc["query"]["offset"]=1
        self.assertEqual(names(run_query(doc)),["A"])
        doc["query"]["limit"]=0
        self.assertEqual(run_query(doc),{"total":2,"entities":[]})

    def test_scalar_operators(self):
        data=[entity(str(i),v=I(i)) for i in (1,2,3)]
        for op,expected in [("EQUAL",["2"]),("NOT_EQUAL",["1","3"]),("LESS_THAN",["1"]),
                            ("LESS_THAN_OR_EQUAL",["1","2"]),("GREATER_THAN",["3"]),
                            ("GREATER_THAN_OR_EQUAL",["2","3"])]:
            self.assertEqual(names(query(data,filter=test_filter("v",op,I(2)))),expected)
        self.assertEqual(names(query(data,filter=test_filter("v","IN",A(I(1),I(3))))),["1","3"])
        self.assertEqual(names(query(data,filter=test_filter("v","NOT_IN",A(I(1),I(3))))),["2"])

    def test_ranges_use_one_indexed_element_and_sort_eligible_values(self):
        data=[entity("split",v=A(I(0),I(100))),entity("A",v=A(I(0),I(5),I(9),I(100))),
              entity("B",v=A(I(2),I(7),I(98)))]
        cond=both(test_filter("v","GREATER_THAN",I(1)),test_filter("v","LESS_THAN",I(10)))
        self.assertEqual(names(query(data,filter=cond,order=[order("v")])),["B","A"])
        self.assertEqual(names(query(data,filter=cond,order=[order("v",True)])),["A","B"])

    def test_equality_and_negative_arrays(self):
        data=[entity("Z",v=A(I(1),I(4))),entity("A",v=A(I(1),I(3),I(4))),entity("X",v=A(I(2)))]
        cond=both(test_filter("v","EQUAL",I(1)),test_filter("v","EQUAL",I(4)))
        self.assertEqual(names(query(data,filter=cond,order=[order("v")])),["Z","A"])
        self.assertEqual(names(query(data,filter=test_filter("v","NOT_EQUAL",I(4)))),["X"])
        self.assertEqual(names(query(data,filter=test_filter("v","NOT_IN",A(I(4),I(5))))),["X"])
        cond=test_filter("v","IN",A(I(2),I(4)))
        self.assertEqual(names(query(data,filter=cond,order=[order("v")])),["X","A","Z"])

    def test_multiple_sort_missing_and_unindexed(self):
        unindexed=dict(I(0),excludeFromIndexes=True)
        data=[entity("Z",v=I(1),w=I(1)),entity("Y",v=I(1),w=I(2)),entity("X",v=I(1),w=I(2)),
              entity("missing",w=I(1)),entity("hidden",v=unindexed,w=I(1)),
              entity("partial",v=A(unindexed,I(4)),w=I(1)),entity("empty",v=A(),w=I(0))]
        self.assertEqual(names(query(data,order=[order("v"),order("w",True)])),["X","Y","Z","partial"])
        self.assertEqual(names(query(data,filter=test_filter("v","EQUAL",I(0)))),[])
        self.assertEqual(names(query(data)),[e["key"]["path"][0]["name"] for e in data])
        data[0]["key"]["path"][0]["kind"]="Other"
        self.assertNotIn("Z",names(query(data)))

    def test_value_type_order_and_large_integers(self):
        data=[entity("string",v=S("字")),entity("null",v={"nullValue":None}),
              entity("higher",v=I(9007199254740993)),entity("lower",v=I(9007199254740992)),
              entity("double",v={"doubleValue":-1e150}),entity("bool",v={"booleanValue":False})]
        self.assertEqual(names(query(data,order=[order("v")])),["null","lower","higher","bool","double","string"])
        self.assertEqual(names(query(data,filter=test_filter("v","EQUAL",{"nullValue":"NULL_VALUE"}))),["null"])

    def test_reject_unsupported_even_without_entities(self):
        for spec in [{"projection":[]},{"offset":True},{"limit":-1},{"order":[order("x"),order("x")]},
                     {"filter":{"compositeFilter":{"op":"OR","filters":[]}}},
                     {"filter":test_filter("v","FUTURE",I(1))},
                     {"filter":test_filter("v","IN",A())},
                     {"filter":test_filter("v","EQUAL",{"integerValue":12})},
                     {"filter":test_filter("v","EQUAL",I(2**63))},
                     {"filter":both(test_filter("x","NOT_IN",A(I(1))),test_filter("y","IN",A(I(1))))},
                     {"filter":test_filter("v","EQUAL",{"doubleValue":float("nan")})},
                     {"filter":test_filter("a.b","EQUAL",I(1))}]:
            with self.subTest(spec=spec),self.assertRaises(ValueError):
                query([],**spec)
        for row in [entity("bad",v={"mapValue":{}}),entity("bad",v=A(A(I(1))))]:
            with self.assertRaises(ValueError):
                query([row])
        with self.assertRaises(ValueError):
            query([entity("duplicate"),entity("duplicate")])

    def test_result_is_isolated(self):
        rows=[entity("sample",v=A(I(1)))]
        original=copy.deepcopy(rows)
        query(rows)["entities"][0]["properties"]["v"]={}
        self.assertEqual(rows,original)

    def test_cli(self):
        cli=[sys.executable,"-B",str(ROOT/"kind_order.py")]
        file=ROOT/"examples/tasks.json"
        for args,input_data in [([str(file)],b""),(["-"],file.read_bytes()),([],file.read_bytes())]:
            p=subprocess.run(cli+args,input=input_data,capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual(names(json.loads(p.stdout)),["B"])
        for data in [b'{"entities":[],"entities":[],"query":{}}',b"{}",b"bad",b"\xff"]:
            p=subprocess.run(cli,input=data,capture_output=True)
            self.assertEqual((p.returncode,p.stdout),(2,b""))
