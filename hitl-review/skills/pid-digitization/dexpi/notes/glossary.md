# Glossary: DEXPI 2.0 (Process focus)
Abbreviations for sources are the same as in lesson-01.md.

| Term | Thai explanation | Source |
|---|---|---|
| DEXPI XML | รูปแบบ XML ใหม่ของ DEXPI 2.0 ใช้เก็บทั้งตัวสเปกและไฟล์ข้อมูลจริง | dexpi.org/specifications; [META] |
| Proteus (Proteus Schema) | รูปแบบ XML เดิมของ DEXPI P&ID (≤1.4) ซึ่ง 2.0 ไม่ต้องใช้แล้ว | [SPEC txt l.5912-5922]; dexpi.org/specifications |
| Model | root element ของทุกไฟล์ DEXPI XML | [META l.44]; [XSD l.859] |
| Import | ประกาศ prefix ของ model ที่อ้างถึง เช่น Core หรือ Process | [REF l.2-3] |
| Object | อินสแตนซ์ของ class ระบุด้วย `type=` | [XSD l.742-767] |
| Components | ค่าแบบ composition (object ลูกอยู่ข้างใน) | [XSD l.769-786] |
| Data | ค่าข้อมูล เช่น String, Double หรือ enum ผ่าน DataReference | [META l.232-241] |
| References | ค่าแบบ reference ชี้ไป `#id` | [XSD l.793-802]; [META l.50-59] |
| EngineeringModel | object ชั้นนอกสุดที่ห่อ ConceptualModel และ Diagram | [CORE l.2632] |
| ConceptualModel | ข้อมูลทางวิศวกรรมที่ไม่รวมกราฟิก (abstract) | [CORE l.3, l.22-24] |
| PlantModel | ConceptualModel ของ P&ID | [PLANT l.6749] |
| ProcessModel | ConceptualModel ของ BFD/PFD | [PROC l.5264] |
| ProcessStep | block หรือกิจกรรมของกระบวนการ (abstract) | [PROC l.2710] |
| Port | จุดเข้าหรือออกของ step ที่เป็นจุดยึดของเส้นเชื่อม | [PROC l.2619] |
| MaterialPort / EnergyPort / InformationPort | port สำหรับวัสดุ พลังงาน และสัญญาณตามลำดับ | [PROC l.2274, 1278, 2067] |
| NominalDirection / PortDirection | ทิศของ port มีค่า Inlet หรือ Outlet | [PROC l.95-97, 2629] |
| ProcessConnection | เส้นเชื่อมระหว่าง port โดยมี Source และ Target (abstract) | [PROC l.2686] |
| Stream | สายวัสดุระหว่าง MaterialPort สองตัว | [PROC l.4402] |
| EnergyFlow / InformationFlow | เส้นพลังงานหรือสัญญาณ | [PROC l.1250, 2057] |
| MaterialTemplate | แม่แบบของวัสดุ (ชุดองค์ประกอบ จำนวนเฟส) ที่กำหนดหัวตาราง stream table | [PROC l.2445] |
| ListOfMaterialComponents | รายการองค์ประกอบสารตามลำดับ | [PROC l.2231] |
| PureMaterialComponent / CustomMaterialComponent | สารบริสุทธิ์ (มี ChEBI/IUPAC id) หรือสารที่ผู้ใช้กำหนดเอง | [PROC l.2910, 775] |
| MaterialState | สถานะของ stream: ค่ารวม (State) และค่ารายเฟส (Phases) | [PROC l.2319] |
| MaterialStateType | ชุดค่าของสถานะ เช่น Density, MassFlow, SpecificEnthalpy, Composition | [PROC l.2341] |
| Composition | สัดส่วน mass/mole fractions เรียงตามลำดับใน ListOfMaterialComponents | [PROC l.426] |
| QualifiedValue / PhysicalQuantity | ค่าตัวเลขพร้อมหน่วย | [SPEC txt l.60486-60500] |
| HierarchyLevel | ระดับของ step เช่น Process, ProcessSection, ProcessTrain, ElementaryFunction | [PROC l.102-108] |
| InstrumentationSystemActivity | วงควบคุมใน PFD (bubble เดียว) | [PROC l.2128]; [MAN1 l.375-380] |
