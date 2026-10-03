"""Starter data: FML T2 hatrack, from "T2 hatrck Child Part BOM.xlsx" (27-Sep-2026).

The Child BOM is the master BOM for now. Both AS-60110 (LH) and AS-60111 (RH)
get the same 47 component lines, one hatrack each.

Changes from the file, all visible in the app so they can be corrected:
* Aluminium rails are counted in pieces (ordered as 4.1 m pieces): qty 1 per
  hatrack and rate = the Child BOM line total (kg x Rs 485/kg).
* Rows without a part number get a temporary TMP- code; rename them in Part
  Master once the real codes exist. The End Cover Support Plate uses ABS10007,
  its code in the Unit-04 schedule and Ace's costing.
* Spelling tidied (e.g. STEPLLER -> Stapler, SUPPPORT -> Support).
"""

# Finished goods: (part_no, part_name, description)
FINISHED_GOODS = [
    ("AS-60110", "Hatrack Assembly LH T2", "FML part code T00686830000358"),
    ("AS-60111", "Hatrack Assembly RH T2", "FML part code T00686830000458"),
]

# Components, in Child BOM order:
# (sr_no, part_no, part_name, category, material, qty, unit, rate, remark)
COMPONENTS = [
    (1, "AP10001", "Vertical Support", "Plastic Moulded", "Nylon", 5, "Nos", 60, ""),
    (2, "AS60112", "AC Duct Assy", "ABS Part", "ABS", 1, "Nos", 2041, ""),
    (3, "ABS10002", "Hatrack End Cover LH", "ABS Part", "ABS", 1, "Nos", 388, ""),
    (4, "AM10301", "End Cover Mounting Bracket - 1", "Sheet Metal", "FE410", 2, "Nos", 64, ""),
    (5, "ABS10003", "ABS Bottom Sheet", "ABS Part", "ABS", 1, "Nos", 3.0743,
     "Child BOM rate is 3.07, which looks like the sheet weight in kg. Check the rate."),
    (6, "AP10002", "Air Vent", "Plastic Moulded", "PP", 6, "Nos", 155, ""),
    (7, "AM10302", "Hatrack Wall Side Mounting Angle", "Sheet Metal", "FE410", 1, "Nos", 290, ""),
    (8, "ABS10004", "Hatrack End Cover RH", "ABS Part", "ABS", 1, "Nos", 388, ""),
    (9, "AP10003", "Lens Cover", "Plastic Moulded", "PP", 5, "Nos", 63,
     "Child BOM unit is Nos; 5 may be metres. Check."),
    (10, "AW10001", "Luggage Base", "Plywood", "Plywood", 21, "Sqft", 35, ""),
    (11, "AW10002", "Base Spacer", "Plywood", "Plywood", 2.5, "Sqft", 35, ""),
    (12, "AL10001", "Rear Side Rail Profile", "Aluminium", "AL-6063", 1, "Nos", 1607.3143,
     "Child BOM: 3.314 kg at Rs 485/kg. Ordered as a 4.1 m piece."),
    (13, "AM10303", "End Cover Mounting Bracket - 2", "Sheet Metal", "FE410", 2, "Nos", 0,
     "Rate is 0 in the Child BOM."),
    (14, "AL10002", "Front Side Rail Profile", "Aluminium", "AL-6063", 1, "Nos", 3255.32,
     "Child BOM: 6.712 kg at Rs 485/kg. Ordered as a 4.1 m piece."),
    (15, "AF10001", "AC Duct Bottom Enclosure - With Paint", "FRP", "FRP", 1, "Nos", 4091, "Supplied finished by Ace."),
    (16, "WF10001", "Luggage Rack Top Carpet", "Fabric", "Fabric", 2.575, "Nos", 145,
     "Child BOM unit is Nos; 2.575 may be sq m. Check."),
    (17, "AM10304", "Plate 01", "Sheet Metal", "FE410", 12, "Nos", 4.5, ""),
    (18, "AM10001", "Plate 02", "Sheet Metal", "FE410", 14, "Nos", 8.8, ""),
    (19, "AM10002", "Plate 03", "Sheet Metal", "FE410", 10, "Nos", 2, ""),
    (20, "AM103119", "M6x20 Bolt", "Hardware", "MS-8.8", 15, "Nos", 1.25, ""),
    (21, "AM103121", "M6 Nut", "Hardware", "MS-8.8", 21, "Nos", 0.8, ""),
    (22, "AM10003", "M8 T Bolt", "Hardware", "FE410", 5, "Nos", 12, ""),
    (23, "MF10003", "M4x25 Self Tapping Screw", "Hardware", "MS-8.8", 48, "Nos", 1, ""),
    (24, "MF10004", "M4x25 Truss Head Screw", "Hardware", "MS-8.8", 4, "Nos", 1, ""),
    (25, "MF10005", "Chicago Screw", "Hardware", "SS", 13, "Nos", 8, ""),
    (26, "MF10007", "Rivet", "Hardware", "AL", 10, "Nos", 1.4, ""),
    (27, "AM103120", "M6x32 Bolt", "Hardware", "MS-8.8", 6, "Nos", 2.2, ""),
    (28, "TMP-M4X32-CSK", "M4x32 CSK Wooden Screw", "Hardware", "MS-8.8", 6, "Nos", 1.2,
     "Child BOM says 'Part To be Created'."),
    (29, "AM103122", "M8 Nut", "Hardware", "MS-8.8", 5, "Nos", 1.2, ""),
    (30, "AM103123", "M6 Washer", "Hardware", "MS", 21, "Nos", 0.46, ""),
    (31, "AM10310", "M8 Washer", "Hardware", "MS", 5, "Nos", 0.73, ""),
    (32, "PU10001", "EPDM Foam Tape 6mm", "Consumable", "EPDM", 1.1, "Mtr", 56.5, ""),
    (33, "TMP-SEALANT", "Sealant (PU)", "Consumable", "PU", 1, "Nos", 280, "No part no. in Child BOM."),
    (34, "TMP-FEVICOL-SP6", "Fevicol SP6", "Consumable", "Synthetic Rubber", 1, "Kg", 245,
     "No part no. in Child BOM."),
    (35, "TMP-DSA-25X2", "DSA Tape 25 x 2 mm (Duct & Air Vent)", "Consumable", "Foam", 2, "Mtr", 60,
     "No part no. in Child BOM."),
    (36, "LED10001", "LED Strip Light 12VDC 4095mm", "Electrical", "LED", 1, "Nos", 525, "Bought by Aadhya."),
    (37, "ABS10008", "AC Duct Sealing (Bezel Ring)", "ABS Part", "ABS", 1, "Nos", 561, ""),
    (38, "ABS10007", "End Cover Support Plate", "ABS Part", "ABS", 1, "Nos", 50,
     "No part no. in Child BOM; ABS10007 is its code in the Unit-04 schedule and Ace costing."),
    (39, "TMP-LED-WIRE", "LED Connecting Wire 0.5 sq mm", "Electrical", "Cable", 2.1, "Mtr", 25,
     "No part no. in Child BOM."),
    (40, "TMP-M5-TEE-NUT", "M5 Tee Nut", "Hardware", "MS", 14, "Nos", 2, "No part no. in Child BOM."),
    (41, "TMP-M5X12-BOLT", "M5x12 mm Bolt", "Hardware", "MS", 14, "Nos", 1, "No part no. in Child BOM."),
    (42, "TMP-M4X32-RH", "M4x32 Round Head Screw", "Hardware", "MS-8.8", 11, "Nos", 1,
     "No part no. in Child BOM."),
    (43, "WF10002", "AC Duct Assy Cover", "Fabric", "Fabric", 0.1225, "Nos", 145,
     "Child BOM unit is Nos; 0.1225 may be sq m. Check."),
    (44, "TMP-STAPLER-PIN", "Stapler Pin", "Hardware", "MS", 100, "Nos", 0.2, "No part no. in Child BOM."),
    (45, "AM10309", "Insert Plate", "Sheet Metal", "FE-410", 2, "Nos", 8.25, ""),
    (46, "TMP-RESIN-COAT", "Plywood Resin Coating", "Consumable", "Resin", 1, "Nos", 50,
     "No part no. in Child BOM."),
    (47, "TMP-STRETCH-WRAP", "Stretch Wrap", "Packing", "", 1, "Nos", 60,
     "No part no. or unit in Child BOM. Unit set to Nos."),
]
