# Kind Order

Evaluate a local, explicitly limited subset of Datastore v1 `RunQuery` against a JSON fixture. Use it to check expected filter, ordering and page results without a database emulator, cloud account, or network access. The output is the match count **before pagination** and the selected entities in page order.

## Run the example

Requires Python 3.11+ and its standard library.

```sh
python kind_order.py examples/tasks.json
python kind_order.py - < examples/tasks.json
python -B -m unittest -v test_kind_order
```

Tasks A, B and C have priorities 2, 3 and 1. With `priority > 1`, descending priority and a limit of one, B is the first result and `total` is 2. An offset of one returns A. A zero limit still reports both matches.

The input is `{"entities":[...],"query":{...}}`. Use one root key per entity (`key.path:[{"kind":"Task","name":"B"}]`). Properties and filter operands use typed REST Value objects, such as `{"integerValue":"3"}`. The full example is in [examples/tasks.json](examples/tasks.json). Use `run_query(document)` from Python to receive `{"total":int,"entities":list}`. Returned entities are independent copies. Both CLI and library validate the query before evaluating entities. The CLI exits 2 with no partial JSON result on invalid data.

## Supported operations

- **Filters.** Use a `propertyFilter`, or nest nonempty `AND` composite filters. Supported operators are EQUAL, NOT_EQUAL, LESS_THAN, LESS_THAN_OR_EQUAL, GREATER_THAN, GREATER_THAN_OR_EQUAL, IN and NOT_IN. IN and NOT_IN take arrays of 1–30 and 1–10 scalar operands, respectively. Multiple equality filters on one array may match different elements. All range bounds on one array must hold for a single indexed element. A negative match excludes the entire entity if any indexed element is prohibited.
- **Order.** Each order specifies a flat property and optional ASCENDING (default) or DESCENDING direction. Multiple sort terms are applied lexicographically. A property restricted by EQUAL is omitted from ordering; IN remains an ordering property. For arrays, ascending uses the smallest admissible element and descending the largest. Range and IN constraints restrict the candidates. Ties in an effective order use ascending root key name. With no effective ordering this tool preserves input order; this is a fixture convention, not a cloud result-order promise.
- **Index and value types.** Missing, empty-array, and wholly excluded properties cannot satisfy a filter or sort term. Support includes a boolean `excludeFromIndexes` on an entity Value or an array member. Explicit null is distinct from missing. Supported types sort as null, signed 64-bit integer, boolean, finite double, string. All integers sort before all doubles, independently of magnitude. Integer payloads must be decimal strings, doubles JSON numbers. Strings retain case; field names are exact. Mixed-type ordering uses the supported type order.
- **Page.** The evaluator filters, sorts, records the count, and only then slices by nonnegative offset and limit. Header counts and results are local output fields, not the wire format of a Cloud Datastore response.

## Boundaries

Only one queried kind, named root keys, flat property references and supported scalar/array values are accepted. Validation covers the entire fixture, including entities outside the query kind. Array members must be scalar. Duplicate entity keys, duplicate JSON fields, unknown operators, unsupported value types and unsupported query fields are errors. No projections, partitions, cursors, ancestor/key filters, nested entity filters, OR, aggregates, or server indexes are implemented.

This subset supports inequalities/negative comparisons on one property only, and at most one IN and one negative filter. NOT_IN cannot be combined with IN or another negative filter. When an effective order and a non-equality-constrained inequality property are both present, that property must lead the effective order. Null comparison operands for NOT_EQUAL or NOT_IN are rejected. These deliberate restrictions avoid returning a plausible answer for a query the tool cannot faithfully cover.

## Provenance and tests

An isolated Java 21 replay used the pinned upstream query and filter methods with in-memory stand-ins for storage and request objects. The input scan order was A (2), B (3), C (1). The range and membership predicates returned all three rows, and asking for descending priority with a one-row limit returned A. Kind Order kept only eligible rows and returned B. Across 12 targeted comparisons the two equality controls agreed and the other 10 results changed to match the expected answers. This experiment measures those exact cases, not a general error rate.

An independent comparison against SQLite used 160 synthetic rows, numeric range and membership filters, tied priorities and 840 combinations of ordering, offsets and limits. All counts and page orders agreed. The cloud service and the full Java emulator were not run.

[Floci GCP issue #1121](https://github.com/floci-io/floci-gcp/issues/1121) and [upstream PR #1141](https://github.com/floci-io/floci-gcp/pull/1141) motivated the fixture. The linked [upstream implementation at be48c83](https://github.com/floci-io/floci-gcp/blob/be48c83c51baf308a0751e0685eff51918eb4c7f/src/main/java/io/floci/gcp/services/datastore/DatastoreService.java#L242-L265) is MIT licensed. This is a separate, standard-library implementation. No Floci code is bundled; the tests use synthetic records and never run a Datastore service.

The published [REST query schema](https://docs.cloud.google.com/datastore/docs/reference/data/rest/v1/Query), [array query semantics](https://docs.cloud.google.com/datastore/docs/concepts/queries#array_values), and [value type ordering](https://docs.cloud.google.com/datastore/docs/concepts/entities#value_type_ordering) describe the source behavior. Kind Order does not claim full Datastore compatibility.

[MIT license](LICENSE) · Copyright 2026 david99inlinz-ai
