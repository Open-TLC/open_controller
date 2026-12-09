# Intergreen matrix comparison

Difference table is calculated as Open Controller minus ITC.
In the difference table, blank cells mean neither matrix has a conflict (both values are zero). A displayed 0 means the conflict exists and the intergreen values match.
Cells marked ! have a conflict in only one matrix: positive values (+...!) mean the conflict exists only in Open Controller; negative values (-...!) mean it exists only in ITC.
The ITC matrix does not contain group 18; affected cells are marked n/a.

## ITC: ITC_266_intergreens.json

Rows are target groups; columns are conflicting groups. Values are seconds.
```text
  R\C |      1 |      2 |      3 |      4 |      5 |      6 |      7 |      8 |      9 |     10 |     11 |     12 |     13 |     14 |     15 |     16 |     17 |     18 |     19 |     20 |     21
- ----|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------
    1 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      3 |      0 |      7 |      0 |      0 |      0 |    n/a |      6 |      5 |      0
    2 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      3 |      0 |      7 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
    3 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      7 |      7 |      0 |      3 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
    4 |      0 |    0.1 |      0 |      0 |      0 |      0 |      0 |      0 |      3 |      0 |      0 |      0 |      0 |      3 |      0 |      6 |      0 |    n/a |      0 |      0 |      0
    5 |      0 |    0.1 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      0 |      3 |      0 |      0 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
    6 |      0 |    0.1 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      0 |    0.1 |      0 |      3 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
    7 |      0 |    0.1 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      0 |      4 |      0 |      3 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
    8 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      1 |      0 |      5 |      4 |      0 |      0 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
    9 |      0 |      0 |      6 |      8 |      3 |      4 |      6 |      5 |      0 |      5 |      0 |      0 |      0 |      3 |      0 |      9 |      0 |    n/a |      0 |      0 |      0
   10 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |    0.1 |      0 |      5 |      4 |      0 |      0 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
   11 |      0 |      0 |      1 |      0 |      0 |      0 |      1 |      4 |      0 |      4 |      0 |      0 |      0 |      0 |      5 |      0 |      0 |    n/a |      0 |      0 |      0
   12 |      9 |      9 |      2 |      0 |      6 |      6 |      2 |      5 |      0 |      5 |      0 |      0 |      0 |      0 |      5 |      0 |      0 |    n/a |     10 |      9 |      0
   13 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
   14 |      0 |      0 |      6 |      8 |      0 |      5 |      6 |      0 |      6 |      0 |      0 |    0.1 |      4 |      0 |      0 |      9 |      4 |    n/a |      0 |      0 |      4
   15 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |     12 |     12 |      0 |      0 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
   16 |      0 |      0 |      0 |      7 |      0 |      0 |      0 |      0 |      7 |      0 |      0 |      0 |      0 |      5 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
   17 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      5 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
   18 |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a
   19 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      0 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
   20 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      3 |      0 |      0 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
   21 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      0 |      0 |    n/a |      0 |      0 |      0
```

## Open Controller: JS1_266_TEST_122026.yaml

Rows are target groups; columns are conflicting groups. Values are seconds.
```text
  R\C |      1 |      2 |      3 |      4 |      5 |      6 |      7 |      8 |      9 |     10 |     11 |     12 |     13 |     14 |     15 |     16 |     17 |     18 |     19 |     20 |     21
 -----|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------
    1 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      8 |      0 |      0 |      0 |      0 |      0 |      0 |      0
    2 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      4 |      0 |      8 |      0 |      0 |      0 |      0 |      0 |      0 |      0
    3 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      5 |      0 |      8 |      8 |      0 |      4 |      0 |      0 |      0 |      0 |      0 |      0 |      0
    4 |      0 |      1 |      0 |      0 |      0 |      0 |      0 |      0 |      3 |      0 |      0 |      0 |      0 |      4 |      0 |      5 |      0 |      0 |      0 |      0 |      0
    5 |      0 |      1 |      0 |      0 |      0 |      0 |      0 |      0 |      5 |      0 |      0 |      4 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0
    6 |      0 |      1 |      0 |      0 |      0 |      0 |      0 |      0 |      5 |      0 |      0 |      1 |      0 |      4 |      0 |      0 |      0 |      0 |      0 |      0 |      0
    7 |      0 |      1 |      0 |      0 |      0 |      0 |      0 |      0 |      5 |      0 |      0 |      5 |      0 |      4 |      0 |      0 |      0 |      0 |      0 |      0 |      0
    8 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      2 |      0 |      1 |      5 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0
    9 |      0 |      0 |      6 |      7 |      3 |      4 |      6 |      6 |      0 |      6 |      0 |      0 |      0 |      4 |      0 |      7 |      0 |      1 |      0 |      0 |      0
   10 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      1 |      0 |      6 |      5 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0
   11 |      0 |      0 |      2 |      0 |      0 |      0 |      2 |      5 |      0 |      5 |      0 |      0 |      0 |      0 |      4 |      0 |      0 |      0 |      0 |      0 |      0
   12 |      8 |      8 |      3 |      0 |      6 |      7 |      3 |      6 |      0 |      6 |      0 |      0 |      0 |      0 |      4 |      0 |      0 |      0 |      8 |      8 |      0
   13 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      5 |      0 |      0 |      0 |      1 |      0 |      0 |      0
   14 |      0 |      0 |      7 |      8 |      0 |      6 |      7 |      0 |      7 |      0 |      0 |      1 |      5 |      0 |      0 |      8 |      8 |      0 |      0 |      0 |      8
   15 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |     13 |     13 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0
   16 |      0 |      0 |      0 |      8 |      0 |      0 |      0 |      0 |      8 |      0 |      0 |      0 |      0 |      6 |      0 |      0 |      0 |      0 |      0 |      0 |      0
   17 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      8 |      0 |      0 |      0 |      0 |      0 |      0 |      0
   18 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      1 |      0 |      0 |      0 |      1 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0
   19 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      8 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0
   20 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      8 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0
   21 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      0 |      8 |      0 |      0 |      0 |      0 |      0 |      0 |      0
```

## Difference: Open Controller - ITC

Rows are target groups; columns are conflicting groups. Values are seconds.
```text
  R\C |      1 |      2 |      3 |      4 |      5 |      6 |      7 |      8 |      9 |     10 |     11 |     12 |     13 |     14 |     15 |     16 |     17 |     18 |     19 |     20 |     21
 -----|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------|--------
    1 |        |        |        |        |        |        |        |        |        |        |        |     +1 |        |     +1 |        |        |        |    n/a |    -6! |    -5! |       
    2 |        |        |        |        |        |        |        |        |        |        |        |     +1 |        |     +1 |        |        |        |    n/a |        |        |       
    3 |        |        |        |        |        |        |        |        |     +1 |        |     +1 |     +1 |        |     +1 |        |        |        |    n/a |        |        |       
    4 |        |   +0.9 |        |        |        |        |        |        |      0 |        |        |        |        |     +1 |        |     -1 |        |    n/a |        |        |       
    5 |        |   +0.9 |        |        |        |        |        |        |     +1 |        |        |     +1 |        |        |        |        |        |    n/a |        |        |       
    6 |        |   +0.9 |        |        |        |        |        |        |     +1 |        |        |   +0.9 |        |     +1 |        |        |        |    n/a |        |        |       
    7 |        |   +0.9 |        |        |        |        |        |        |     +1 |        |        |     +1 |        |     +1 |        |        |        |    n/a |        |        |       
    8 |        |        |        |        |        |        |        |        |     +1 |        |     -4 |     +1 |        |        |        |        |        |    n/a |        |        |       
    9 |        |        |      0 |     -1 |      0 |      0 |      0 |     +1 |        |     +1 |        |        |        |     +1 |        |     -2 |        |    n/a |        |        |       
   10 |        |        |        |        |        |        |        |        |   +0.9 |        |     +1 |     +1 |        |        |        |        |        |    n/a |        |        |       
   11 |        |        |     +1 |        |        |        |     +1 |     +1 |        |     +1 |        |        |        |        |     -1 |        |        |    n/a |        |        |       
   12 |     -1 |     -1 |     +1 |        |      0 |     +1 |     +1 |     +1 |        |     +1 |        |        |        |        |     -1 |        |        |    n/a |     -2 |     -1 |       
   13 |        |        |        |        |        |        |        |        |        |        |        |        |        |     +1 |        |        |        |    n/a |        |        |       
   14 |        |        |     +1 |      0 |        |     +1 |     +1 |        |     +1 |        |        |   +0.9 |     +1 |        |        |     -1 |     +4 |    n/a |        |        |     +4
   15 |        |        |        |        |        |        |        |        |        |        |     +1 |     +1 |        |        |        |        |        |    n/a |        |        |       
   16 |        |        |        |     +1 |        |        |        |        |     +1 |        |        |        |        |     +1 |        |        |        |    n/a |        |        |       
   17 |        |        |        |        |        |        |        |        |        |        |        |        |        |     +3 |        |        |        |    n/a |        |        |       
   18 |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a |    n/a
   19 |        |        |        |        |        |        |        |        |        |        |        |     +4 |        |        |        |        |        |    n/a |        |        |       
   20 |        |        |        |        |        |        |        |        |        |        |        |     +5 |        |        |        |        |        |    n/a |        |        |       
   21 |        |        |        |        |        |        |        |        |        |        |        |        |        |     +4 |        |        |        |    n/a |        |        |       
```


## Conflict pair summary

Pairs are listed from target group (row) to conflict group (column). Pairs involving group 18 are excluded because group 18 is absent from the ITC matrix.

### Conflict missing from OC (ITC > 0, OC = 0)

- Target group 1 -> conflict group 19: OC 0 s, ITC 6 s
- Target group 1 -> conflict group 20: OC 0 s, ITC 5 s

### Conflict extra in OC (OC > 0, ITC = 0)

No pairs.

## Difference summary

Differences are Open Controller minus ITC. The 76 comparable cells with a conflict in at least one matrix are classified as follows (cells where both values are zero are excluded; group 18 is not comparable):

- Exact match: 7
- OC is +0.8 to +1.1 s higher: 50 (43 at +1.0 s; 7 at +0.9 s)
- OC is more than +1.1 s higher: 6
- OC is lower than ITC: 13

The cluster of about +1 s differences may be related to whether the 1-second red-amber interval at green start was included in the calculation. This is a possible explanation, not something established by the matrices alone.
