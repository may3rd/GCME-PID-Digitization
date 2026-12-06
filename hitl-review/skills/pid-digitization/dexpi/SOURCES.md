# DEXPI library: sources

Downloaded on 2026-10-27 (ICT, UTC+7). Root: `/workspace/dexpi`. Times below are in ICT.
Current release: **DEXPI 2.0.1** (2026-09-30). It replaces 2.0.0 (2025-10-10), and the spec recommends switching to it.
Licence of the specification: **CC BY 4.0** (`spec/DEXPI_Specification_2.0.1.txt`, lines 45-48).

## spec/ (PDFs, plus `pdftotext -layout` .txt copies for grep)
| File | URL | Version / date | Contents |
|---|---|---|---|
| DEXPI_Specification_2.0.1.pdf | https://dexpi.org/wp-content/uploads/2026/09/DEXPI_Specification_2.0.1.pdf | 2.0.1, 2026-09-30 | Full spec. 2.1 DEXPI XML; 3.1 Core; 3.2 Plant (P&ID); 3.3 Process (txt l.43686, PDF p.766); 4.1 Glossary; 4.2 Reference P&ID; 4.3 Changelog |
| DEXPI_Specification_2.0.pdf | https://dexpi.org/wp-content/uploads/2025/10/DEXPI_Specification_2.0.pdf | 2.0.0, 2025-10 | Previous release |
| DEXPI-Process-1.0-Manual.pdf | https://dexpi.org/wp-content/uploads/2023/12/DEXPI-Process-1.0-Manual.pdf | Process 1.0, 2023-12-08 | Predecessor manual: modelling ideas, reference BFD/PFD. **Not 2.0 normative** |
| DEXPI-Process-1.0-Information-Model.pdf | https://dexpi.org/wp-content/uploads/2020/09/DEXPI-Process-1.0-Information-Model.pdf | Process 1.0 | Predecessor information model. **Not 2.0 normative** |

HTML spec (online, not mirrored): https://dexpi.org/specification/2.0.1/html/ . Class pages: `.../html/models/Process/Process/<Class>.html`. I checked that Stream.html, ProcessModel.html and basics/metamodel_and_exchange_format.html return HTTP 200.
Overview page: https://dexpi.org/specifications/ (says 2.0 is the first version that uses DEXPI XML and does not need Proteus).

## schema/
| Path | URL | Notes |
|---|---|---|
| dexpi-xml-models-2.0.1/{Builtin,Core,Plant,Process}.xml, DEXPI_XML_Schema.xsd | https://dexpi.org/specification/2.0.1/html/_static/<file> | **Main source.** The information model itself, written in DEXPI XML. Process.xml has 5317 lines |
| dexpi-xml-models-2.0.0/... | https://dexpi.org/specification/2.0/html/_static/<file> | 2.0.0, for diffs |
| DEXPI_XML_Schema.xsd | repo copy of src/documentation/_static/DEXPI_XML_Schema.xsd | Identical to the 2.0.1 web copy (diff empty) |
| specificator-model-2.0.1/model/ | copy of repos/Specification/src/model | Python source from which the spec is generated |
| dexpi-2.0.1-supporting/"DEXPI 2.0.1"/ | https://nextcloud.dexpi.org/s/9KyzZZjXQ4cG3rr/download (zip in supporting/) | EA model .qea, XMI (Dexpi.xmi, Modelio), EA HTML export, readme |
| dexpi-2.0-supporting/"DEXPI 2.0"/ | https://nextcloud.dexpi.org/s/oMjCAyPWLZPqTAB/download | Same set for 2.0.0 |

The model URIs `https://data.dexpi.org/models/2.0.1/*.xml` are identifiers. They could not be downloaded (TLS name mismatch, HTTP 500).

## examples/
| Path | Source | Notes |
|---|---|---|
| pid/reference_pid_2.0.1.xml | repo src/documentation/_static/reference_pid.xml (same file as the web _static copy) | **Official** DEXPI 2.0.1 instance. It is a **P&ID (Plant model)**, 32094 lines |
| pid/reference_pid_2.0.1_dexpi.org.xml, pid/reference_pid_2.0.0_dexpi.org.xml | dexpi.org _static | Web copies |
| pid/pyDEXPI_C01V04-VER.EX01_proteus.xml | pyDEXPI data/ | **Proteus** format, DEXPI 1.3 (old format) |
| process/minimal_process_CONSTRUCTED.xml | **I wrote it (Grok Bot). Not official** | Teaching example: Source → Pumping → Sink. Uses only names found in Process.xml |
| process/minimal_process_CONSTRUCTED_with_errors.xml | **I wrote it (Grok Bot)** | Negative test with 3 deliberate errors |

## repos/ (git clones)
| Repo | Commit | Date (ICT) | Licence | Notes |
|---|---|---|---|---|
| https://gitlab.com/dexpi/Specification | eef0f0c6e8ed (tag V2.0.1) | 2026-09-30 23:17 | Spec text is CC BY 4.0. No LICENSE file in the repo | src/model/*.py, src/documentation (rst, xsd, reference_pid), changelog.rst |
| https://gitlab.com/dexpi/TrainingTestCases | a23d61e2e089 | 2024-10-17 15:15 | CC BY 4.0 (LICENSE) | Folders `dexpi 1.2` and `dexpi 1.3` only (Proteus P&IDs). No 2.0 or Process files |
| https://github.com/process-intelligence-research/pyDEXPI | 83e5a11c4af3 | 2026-04-14 19:32 | AGPL-3.0 | Supports DEXPI 1.3 (README l.16). Proteus loader only |
| https://gitlab.com/dexpi/dexpi-verificator | a60d9738c316 | 2026-04-23 15:39 | none in repo | README and ideas.md only |
| https://gitlab.com/dexpi/dexpi-viewer | 2cfaa5928547 | 2026-04-23 15:51 | none in repo | README only |

## tools/ (my own scripts, not official)
- `validate.py`: validates files against the XSD with lxml 6.1.3.
- `tools/check_semantics.py`: checks that class names, property names and property kinds exist in Core/Plant/Process.xml and that every #ref resolves. It does not check multiplicities or data types.

## Not found in any real source
- An official DEXPI 2.0/2.0.1 **Process (PFD/BFD) instance file**, that is, a complete `Process/ProcessModel` example. The spec gives only one-object snippets per class ("Example in DEXPI XML").
- `MetaData.xml`, which Core.xml and Process.xml import. The _static URL returns 404.
- An explicit mapping between Process objects and Plant objects. Process.xml contains no `Plant/` references, and Plant.xml contains no `Process/` references.
