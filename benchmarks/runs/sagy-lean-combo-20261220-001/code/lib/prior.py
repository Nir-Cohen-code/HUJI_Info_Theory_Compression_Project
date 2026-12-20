"""Prior knowledge shipped inside the coder (survey, section 9).

A scheme "primes" its model by running it over PRIMER before the real
data, discarding the output. Both sides do the same, so the model starts
from an informative state instead of from nothing. The cost in the
score is zero; in theory it is L(D), here len(PRIMER) bytes.

* MAT_HEADER: the 192-byte MATLAB v5 header every sample starts with.
  Only the creation time differs between files; it is zeroed here.
* WIKI: a MediaWiki XML export skeleton and generic English/wikitext,
  written by hand from the public export format (not from any sample).
"""
from __future__ import annotations

MAT_HEADER = (
    b"MATLAB 5.0 MAT-file, Platform: MACI64, Created on: "
    b"Sun Dec 11 00:00:00 2022" + b" " * 41
    + bytes.fromhex(
        "00000000000000000001494d0e00000038000100060000000800000006000000"
        "0000000005000000080000000100000000000100010000000500000044656c74"
        "610000000200000000000100"
    )
)
assert len(MAT_HEADER) == 192

WIKI = (
    b"  <page>\n"
    b"    <title>Example article</title>\n"
    b"    <id>1000</id>\n"
    b"    <revision>\n"
    b"      <id>15898948</id>\n"
    b"      <timestamp>2005-06-14T08:12:47Z</timestamp>\n"
    b"      <contributor>\n"
    b"        <username>Editor</username>\n"
    b"        <id>12345</id>\n"
    b"      </contributor>\n"
    b"      <minor />\n"
    b"      <comment>/* History */ fixed links</comment>\n"
    b"      <text xml:space=\"preserve\">"
    b"'''Example''' is a [[city]] in the [[United States|U.S.]] state "
    b"of [[California]]. It was founded in the [[19th century]] and is "
    b"the [[county seat]] of the county. The population was 12,345 at "
    b"the [[2000]] [[census]].\n\n"
    b"== History ==\n"
    b"The area was first settled by [[Europe]]an farmers, who were "
    b"followed by the [[railroad]]. During the [[World War II|Second "
    b"World War]], the town became an important centre for the "
    b"production of [[aircraft]] and other materials. In [[1950]] the "
    b"city had a population of about 5,000 people, and by the end of "
    b"the century it had grown to more than twice that number.\n\n"
    b"== Geography ==\n"
    b"According to the [[United States Census Bureau]], the city has a "
    b"total area of 4.2 [[square mile]]s (10.9 km&lt;sup&gt;2&lt;/sup&gt;)"
    b". It is located on the [[river]], about 20 miles from the "
    b"[[Pacific Ocean]].\n\n"
    b"=== Notable people ===\n"
    b"* [[John Smith (writer)|John Smith]], an [[English language|"
    b"English]] writer and [[poet]]\n"
    b"* [[Mary Jones]], a [[politician]] who was elected to the "
    b"[[United States House of Representatives|House]] in 1960\n\n"
    b"{{main|History of the region}}\n"
    b"{{cite web|url=http://www.example.com/|title=Official website}}"
    b"\n&lt;ref&gt;{{cite book|title=The History|author=Smith, John|"
    b"year=1998}}&lt;/ref&gt;\n\n"
    b"== See also ==\n"
    b"* [[List of cities in California]]\n\n"
    b"== External links ==\n"
    b"* [http://www.example.org/ Official website]\n\n"
    b"{{US-geo-stub}}\n\n"
    b"[[Category:Cities in California]]\n"
    b"[[Category:County seats in California]]\n\n"
    b"[[de:Example]]\n[[fr:Example]]</text>\n"
    b"    </revision>\n"
    b"  </page>\n"
)
