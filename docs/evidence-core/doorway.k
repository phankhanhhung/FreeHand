-- Synthetic design exercise only. Not a building code or an import from real CAD/BIM files.
module doorway

concept Inspection
  has sameOccurrence: Bool fixed
  has applicableRevision: Bool fixed
  has sameMeasure: Bool fixed
  has checkedMeasurement: Bool fixed
  has minimumMm: Real fixed
  has lowerMm: Real fixed
  has upperMm: Real fixed
  has comparable: Bool fixed
  has meetsMinimum: Bool fixed

law ComparableEvidence
  for every x: Inspection
  given x.sameOccurrence = true and x.applicableRevision = true
  given x.sameMeasure = true and x.checkedMeasurement = true
  given x.lowerMm >= 0 and x.upperMm >= x.lowerMm and x.minimumMm > 0
  states x.comparable = true

law DefinitelyBelow
  for every x: Inspection
  given x.comparable = true and x.upperMm < x.minimumMm
  states x.meetsMinimum = false

law DefinitelyEnough
  for every x: Inspection
  given x.comparable = true and x.lowerMm >= x.minimumMm
  states x.meetsMinimum = true

scenario SourceOnly
  let d: Inspection
  given d.minimumMm = 850
  given d.applicableRevision = true
  ask d.meetsMinimum

case Below of SourceOnly
  assume d.sameOccurrence = true
  assume d.sameMeasure = true
  assume d.checkedMeasurement = true
  assume d.lowerMm = 839
  assume d.upperMm = 845
  ask d.meetsMinimum

case Overlap of SourceOnly
  assume d.sameOccurrence = true
  assume d.sameMeasure = true
  assume d.checkedMeasurement = true
  assume d.lowerMm = 845
  assume d.upperMm = 851
  ask d.meetsMinimum

case Above of SourceOnly
  assume d.sameOccurrence = true
  assume d.sameMeasure = true
  assume d.checkedMeasurement = true
  assume d.lowerMm = 852
  assume d.upperMm = 858
  ask d.meetsMinimum

case UnknownDoor of SourceOnly
  assume d.sameMeasure = true
  assume d.checkedMeasurement = true
  assume d.lowerMm = 839
  assume d.upperMm = 845
  ask d.meetsMinimum
