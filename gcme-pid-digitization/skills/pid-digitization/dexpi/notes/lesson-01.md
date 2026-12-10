# บทที่ 1: DEXPI 2.0 กับ Process model (เน้น PFD)

> ตัวย่อแหล่งอ้างอิง (path อยู่ใต้ `/workspace/dexpi`; URL ดูใน `SOURCES.md`)
> - **[SPEC]** = `spec/DEXPI_Specification_2.0.1.pdf` (บรรทัด = `spec/DEXPI_Specification_2.0.1.txt`)
> - **[PROC]** = `schema/dexpi-xml-models-2.0.1/Process.xml` · **[CORE]** = `.../Core.xml` · **[PLANT]** = `.../Plant.xml`
> - **[XSD]** = `schema/DEXPI_XML_Schema.xsd` · **[META]** = `repos/Specification/src/documentation/basics/metamodel_and_exchange_format.rst`
> - **[REF]** = `examples/pid/reference_pid_2.0.1.xml` · **[CHG]** = `repos/Specification/src/documentation/appendix/changelog.rst`
> - **[MAN1]** = `spec/DEXPI-Process-1.0-Manual.txt` (ฉบับ 1.0 รุ่นก่อน ใช้อธิบายแนวคิดเท่านั้น ไม่ใช่ข้อกำหนดของ 2.0)

## 1. DEXPI 2.0 คืออะไร
- เป็นมาตรฐานแลกเปลี่ยนข้อมูล engineering ระหว่างซอฟต์แวร์ CAE ฉบับ 2.0 ครอบคลุม **BFD และ PFD** ("process model") และ **P&ID** ("plant model") ไว้ในสเปกเดียวกัน และรองรับการส่งผลจาก simulation เช่น stream table ด้วย [SPEC p.8, txt l.133-139]
- ปัจจุบันมีฉบับ **2.0.1** (2026-09-30) ซึ่งแทนที่ 2.0.0 สเปกเผยแพร่ภายใต้ CC BY 4.0 [SPEC txt l.45-48; `SOURCES.md`]
- 2.0 เป็นฉบับแรกที่ใช้ **DEXPI XML** ทั้งในการเขียนตัวสเปกเองและในการเก็บไฟล์ข้อมูลจริง จึงใช้งานได้โดยไม่ต้องพึ่ง Proteus XML อีก [https://dexpi.org/specifications/] สไลด์ในสเปกระบุว่า DEXPI XML คือ "simple replacement for Proteus in case of P&ID" [`repos/Specification/src/documentation/basics/dexpixml1.png`]

## 2. ส่วนประกอบ: Core / Plant (P&ID) / Process
| ส่วน | ไฟล์ model | root class | อ้างอิง |
|---|---|---|---|
| Core | Core.xml | `EngineeringModel` (ตัวห่อ) + `ConceptualModel` (abstract) | [CORE l.3, l.2632] |
| Plant = P&ID | Plant.xml | `PlantModel` (supertype `Core/ConceptualModel`) | [PLANT l.6749] |
| Process = BFD/PFD | Process.xml | `ProcessModel` (supertype `Core/ConceptualModel`) | [PROC l.5264] |

- `EngineeringModel` มี composition ชื่อ `ConceptualModel` (0..1) และ `Diagram` (0..1) [CORE l.2632-2640] ดังนั้นไฟล์หนึ่งไฟล์จะมี PlantModel **หรือ** ProcessModel เพียงหนึ่งอย่าง (ข้อนี้อนุมานจาก upper=1)
- Process กับ Plant เป็นพี่น้องกัน คือต่างก็เป็น subtype ของ `ConceptualModel` และใช้ Core ร่วมกัน ผมไม่พบการอ้างอิงข้ามระหว่างสองส่วนใน model files (Process.xml ไม่มี `Plant/` และ Plant.xml ไม่มี `Process/`)
- แนวคิดตาม MAN1: Process model บรรยาย "process ... as distinct from the plant" โดยมองเป็น process step ที่เชื่อมต่อกัน ส่วนสัญลักษณ์ใน PFD "does not directly represent a piece of equipment, rather the activity" [MAN1 l.120-122, l.979-980]

## 3. โครงไฟล์ DEXPI XML (ใช้กับทั้ง Process และ P&ID)
กติกาทั่วไป [META]:
- root element ต้องเป็น `Model` [META l.44; XSD l.859-861 ซึ่งเป็น global element เพียงตัวเดียว]
- มี `Import prefix=... source=...` ตามด้วยข้อมูล
- ข้อมูลอยู่ใน `Object type="..."` ซึ่งมีลูกได้ 3 แบบ [XSD l.742-767]
  - `Components property=` ใช้กับ composition (object ลูกอยู่ข้างใน) [XSD l.769-786]
  - `Data property=` ใช้กับค่าข้อมูล เช่น `<String>`, `<Double>`, `<DataReference>` (enum)
  - `References property= objects="#id"` ใช้กับ reference (ชี้ไป `id`) [XSD l.793-802]
- `id` ต้องไม่ซ้ำกันในไฟล์ และการอ้างถึง id ต้องขึ้นต้นด้วย `#` [META l.50-59]
- ชื่อ type เขียนเป็น `prefix/Package.Class` เช่น `Process/Process.Stream` [META l.85-96]

โครงจริงจาก reference P&ID ทางการ [REF l.1-6]:
```xml
<Model name="example" uri="http://www.example.org">
  <Import prefix="Core" source="https://data.dexpi.org/models/2.0.1/Core.xml"/>
  <Import prefix="Plant" source="https://data.dexpi.org/models/2.0.1/Plant.xml"/>
  <Object type="Core/EngineeringModel">
    <Components property="ConceptualModel">
      <Object id="PlantModel1" type="Plant/PlantModel">
```
**ข้อควรระวัง:** ผมไม่พบไฟล์ตัวอย่าง Process ฉบับเต็มที่เป็นทางการ ไฟล์ Process ควรมีโครงเดียวกันแต่ใช้ `Process/ProcessModel` แทน ซึ่งผมเขียนตัวอย่างไว้เองที่ `examples/process/minimal_process_CONSTRUCTED.xml` (**ไม่ใช่ของทางการ**)

## 4. Class หลักของ Process model (2.0.1)
`ProcessModel` [PROC l.5264-5313] เก็บ composition: `ProcessSteps`, `ProcessConnections`, `MaterialTemplates`, `MaterialStates`, `MaterialComponents`, `ListsOfMaterialComponents`, `InstrumentationSystemActivities`
(ใน 2.0.1 มีการลบ `Compositions` และ `MaterialStateTypes` ออกจาก ProcessModel [CHG l.39-41])

| ความหมายทางวิศวกรรม | Class | ประเด็นสำคัญ | อ้างอิง |
|---|---|---|---|
| หน่วย/กิจกรรม (block) | `ProcessStep` (abstract) | มี `Identifier` 1..1, `Ports`, `SubProcessSteps`, `HierarchyLevel` | [PROC l.2710-2810] |
| ตัวอย่าง step | `Pumping`, `Compressing`, `Mixing`, `Distilling`, `SeparatingByFlash`, `Source`, `Sink` ... | ตั้งชื่อเป็น**กิจกรรม** ไม่ใช่ชื่ออุปกรณ์ | [PROC l.2864, 521, 2593, 798, 3529, 4012, 3971] |
| จุดต่อ | `Port` (abstract) → `MaterialPort`, `EnergyPort`, `InformationPort` | `NominalDirection` = `Inlet`/`Outlet` (1..1), `ConnectorReference` → connection (1..1) | [PROC l.2619-2646, 2274, 1278, 2067, 95-97] |
| เส้นเชื่อม | `ProcessConnection` (abstract) → `Stream`, `EnergyFlow`, `InformationFlow` | `Source` และ `Target` → Port (ตัวละ 1..1), `Label` 1..1 | [PROC l.2686-2709] |
| สายวัสดุ | `Stream` | `MassFlow`, `VolumeFlow`, `Pressure`, `Temperature`, `MaterialTemplateReference`, `MaterialStateReference` | [PROC l.4402-4477] |
| แม่แบบวัสดุ / thermo | `MaterialTemplate` | `ListOfComponents` → `ListOfMaterialComponents` (1..1), `NumberOfPhases` และกำหนดหัวตาราง stream table | [PROC l.2445-2478] |
| องค์ประกอบสาร | `PureMaterialComponent` / `CustomMaterialComponent` | PureMaterialComponent มี `ChEBI_identifier`, `IUPAC_identifier` | [PROC l.2910, 775] |
| สถานะของ stream | `MaterialState` → `MaterialStateType` | `State` (ค่ารวม) + `Phases` (ค่ารายเฟส) และใช้ `Composition` สำหรับ fractions | [PROC l.2319-2444, 426] |

ตัวอย่างจริงจากสเปก (Stream) [SPEC §3.3.3 Stream, p.1021, txt l.60486-60500]:
```xml
<Object type="Process/Process.Stream">
   <Components property="MassFlow">
     <Object type="Core/QualifiedValue">
       <Data property="Value">
         <AggregatedDataValue type="Core/PhysicalQuantities.PhysicalQuantity">
           <Data property="Unit">
             <DataReference data="Core/PhysicalQuantities.MassFlowRateUnit.KilogramPerHour"/>
           </Data>
           <Data property="Value"><Double>45.0</Double></Data>
```
**การเชื่อมต่อ (topology):** step มี Port (composition) และ Stream ชี้ `Source`/`Target` ไปที่ Port ส่วน Port ชี้กลับมาที่ Stream ผ่าน `ConnectorReference` ดูตัวอย่างได้ที่ `examples/process/minimal_process_CONSTRUCTED.xml` l.14-71

## 5. การตรวจ (validation) ด้วย lxml
- ไฟล์ทางการทุกไฟล์ (Core/Plant/Process/Builtin.xml และ reference_pid 2.0.0/2.0.1) ผ่าน XSD ส่วนไฟล์ Proteus (root `PlantModel`) ไม่ผ่าน เพราะไม่ใช่ DEXPI XML
- **สิ่งที่ต้องรู้:** XSD ตรวจแค่โครง Model/Object/Components/... ไม่ตรวจชื่อ class หรือ property ไฟล์ `..._with_errors.xml` ที่ใส่ class ปลอม `Pump`, property ปลอม `Direction` และ `#S9` ที่ไม่มีอยู่จริง **ก็ยังผ่าน XSD**
- สคริปต์ `tools/check_semantics.py` (ผมเขียนเอง) เทียบชื่อกับ Process.xml และจับได้ครบทั้ง 3 จุด ส่วน reference P&ID ได้ 0 issue

## 6. แบบฝึกหัด
1. เปิด [PROC] ที่ `<ConcreteClass name="SeparatingByFlash"` (l.3529) แล้วไล่ `superTypes` ขึ้นไปจนถึง `ProcessStep` จากนั้นตอบว่า Port ของมันมาจาก property ไหน (คำใบ้: [CHG l.47])
2. แก้ `examples/process/minimal_process_CONSTRUCTED.xml` โดยเพิ่ม `Mixing` ที่มี inlet 2 port และ outlet 1 port พร้อม Stream 3 เส้น จากนั้นรัน
   `python3 validate.py schema/DEXPI_XML_Schema.xsd <ไฟล์>` และ `python3 tools/check_semantics.py <ไฟล์>` ต้องได้ 0 issue ทั้งคู่ แล้วอธิบายว่าทำไมสองเครื่องมือจึงจับ error ได้ไม่เท่ากัน
