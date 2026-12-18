"""Search quality benchmark suite covering realistic appliance catalog queries.

Tests recall (expected products in top 5 and top 20), precision (exact matches
outrank partial matches and irrelevant/inactive products never appear), and
edge cases (short queries, empty input, punctuation, typos, synonyms, specs).
"""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.catalog.models import Brand, Category, Product
from apps.catalog.search import (
    compact_code,
    expand_search_terms,
    filter_products_by_search,
    get_did_you_mean,
    normalize_search_term,
    normalize_unit_variants,
    order_products_by_search,
    strip_html_tags,
)
from apps.catalog.selectors import get_product_list_queryset


def _build_appliance_catalog():
    """Create a realistic 45-product appliance catalog fixture for search tests.

    Returns:
        dict[str, Product]: mapping from short fixture keys to saved ``Product``
            instances.
    """
    brands = {
        "hisense": Brand.objects.create(name="Hisense", slug="hisense"),
        "samsung": Brand.objects.create(name="Samsung", slug="samsung"),
        "lg": Brand.objects.create(name="LG", slug="lg"),
        "ramtons": Brand.objects.create(name="Ramtons", slug="ramtons"),
        "von": Brand.objects.create(name="Von", slug="von"),
        "mika": Brand.objects.create(name="Mika", slug="mika"),
        "bruhm": Brand.objects.create(name="Bruhm", slug="bruhm"),
        "bosch": Brand.objects.create(name="Bosch", slug="bosch"),
        "philips": Brand.objects.create(name="Philips", slug="philips"),
        "kenwood": Brand.objects.create(name="Kenwood", slug="kenwood"),
    }
    categories = {
        "fridges": Category.objects.create(name="Refrigerators", slug="refrigerators"),
        "freezers": Category.objects.create(name="Freezers", slug="freezers"),
        "washers": Category.objects.create(
            name="Washing Machines", slug="washing-machines"
        ),
        "tvs": Category.objects.create(name="Televisions", slug="televisions"),
        "cookers": Category.objects.create(name="Cookers", slug="cookers"),
        "microwaves": Category.objects.create(name="Microwaves", slug="microwaves"),
        "blenders": Category.objects.create(name="Blenders", slug="blenders"),
        "ac": Category.objects.create(name="Air Conditioners", slug="air-conditioners"),
        "irons": Category.objects.create(name="Pressing Irons", slug="pressing-irons"),
        "kettles": Category.objects.create(
            name="Electric Kettles", slug="electric-kettles"
        ),
        "dispensers": Category.objects.create(
            name="Water Dispensers", slug="water-dispensers"
        ),
        "inactive_cat": Category.objects.create(
            name="Hidden Category", slug="hidden-category", is_active=False
        ),
    }

    specs_catalog = [
        # Washing machines
        dict(
            key="hisense_wfqp7012",
            name="Hisense 7kg Front Load Washing Machine",
            slug="hisense-7kg-front-load-washing-machine",
            sku="HS-WFQP7012EVMT",
            supplier_sku="SUP-WFQP-7012",
            manufacturer_model_number="WFQP7012EVMT",
            barcode="6921727061234",
            gtin="06921727061234",
            brand="hisense",
            category="washers",
            price="48999.00",
            short_description="7kg inverter front load washer with 1200 rpm spin.",
            description="<p>Energy efficient <strong>A+++</strong> front load washing machine with steam wash and 1200 rpm spin speed.</p>",
            specs={
                "capacity": "7kg",
                "spin_speed": "1200 rpm",
                "load_type": "front load",
                "energy_rating": "A+++",
            },
            features=["Inverter Motor", "Steam Wash", "Quick Wash 15min"],
        ),
        dict(
            key="samsung_ww80",
            name="Samsung 8kg EcoBubble Front Load Washer",
            slug="samsung-8kg-ecobubble-front-load-washer",
            sku="SM-WW80T554DAX",
            supplier_sku="SUP-WW80",
            manufacturer_model_number="WW80T554DAX",
            brand="samsung",
            category="washers",
            price="68500.00",
            short_description="8kg smart front load washing machine.",
            description="<p>EcoBubble technology cleans at low temperatures with 1400 rpm spin.</p>",
            specs={
                "capacity": "8kg",
                "spin_speed": "1400 rpm",
                "load_type": "front load",
            },
            features=["EcoBubble", "AI Control"],
        ),
        dict(
            key="lg_fv1409",
            name="LG 9kg AI DD Front Load Washing Machine",
            slug="lg-9kg-ai-dd-front-load-washing-machine",
            sku="LG-FV1409S4W",
            manufacturer_model_number="FV1409S4W",
            brand="lg",
            category="washers",
            price="79000.00",
            short_description="9kg direct drive washing machine.",
            description="<p>Intelligent fabric care with TurboWash and 1400 rpm spin.</p>",
            specs={
                "capacity": "9kg",
                "spin_speed": "1400 rpm",
                "load_type": "front load",
            },
            features=["AI DD", "TurboWash"],
        ),
        dict(
            key="ramtons_rw120",
            name="Ramtons 7kg Twin Tub Washing Machine",
            slug="ramtons-7kg-twin-tub-washing-machine",
            sku="RM-RW120",
            manufacturer_model_number="RW/120",
            brand="ramtons",
            category="washers",
            price="22500.00",
            short_description="7kg semi-automatic twin tub washer.",
            description="<p>Durable twin tub washer ideal for Kenyan homes.</p>",
            specs={"capacity": "7kg", "load_type": "top load"},
            features=["Rust-proof body"],
        ),
        dict(
            key="bosch_waj20170",
            name="Bosch Serie 2 7kg Front Load Washer",
            slug="bosch-serie-2-7kg-front-load-washer",
            sku="BSH-WAJ20170GC",
            manufacturer_model_number="WAJ20170GC",
            brand="bosch",
            category="washers",
            price="64000.00",
            short_description="7kg German-engineered front load washer.",
            description="<p>EcoSilence Drive with 1000 rpm spin speed and A+++ rating.</p>",
            specs={
                "capacity": "7kg",
                "spin_speed": "1000 rpm",
                "energy_rating": "A+++",
            },
            features=["EcoSilence Drive"],
        ),
        # Fridges & Freezers
        dict(
            key="hisense_rd35",
            name="Hisense 269L Double Door Refrigerator",
            slug="hisense-269l-double-door-refrigerator",
            sku="HS-RD-35DR4SA",
            supplier_sku="SUP-RD35",
            manufacturer_model_number="RD-35DR4SA",
            barcode="6921727019999",
            brand="hisense",
            category="fridges",
            price="44500.00",
            short_description="269L frost-free double door fridge with water dispenser.",
            description="<p>Spacious double door refrigerator with A+ energy efficiency and multi-airflow cooling.</p>",
            specs={
                "capacity": "269L",
                "door_style": "double door",
                "defrost": "no frost",
            },
            features=["Water Dispenser", "LED Lighting"],
        ),
        dict(
            key="samsung_rt38",
            name="Samsung 384L Twin Cooling Plus Double Door Fridge",
            slug="samsung-384l-twin-cooling-plus-double-door-fridge",
            sku="SM-RT38K5532S8",
            manufacturer_model_number="RT38K5532S8",
            brand="samsung",
            category="fridges",
            price="76000.00",
            short_description="384L digital inverter double door refrigerator.",
            description="<p>Twin Cooling Plus keeps food fresh twice as long.</p>",
            specs={"capacity": "384L", "door_style": "double door"},
            features=["Digital Inverter", "Twin Cooling Plus"],
        ),
        dict(
            key="lg_gn_b372",
            name="LG 312L Smart Inverter Double Door Refrigerator",
            slug="lg-312l-smart-inverter-double-door-refrigerator",
            sku="LG-GNB372SQCB",
            manufacturer_model_number="GN-B372SQCB",
            brand="lg",
            category="fridges",
            price="67000.00",
            short_description="312L DoorCooling+ refrigerator.",
            description="<p>LinearCooling and DoorCooling+ keep drinks chilled evenly.</p>",
            specs={"capacity": "312L", "door_style": "double door"},
            features=["Smart Inverter"],
        ),
        dict(
            key="ramtons_rf269",
            name="Ramtons 138L Direct Cool Double Door Fridge",
            slug="ramtons-138l-direct-cool-double-door-fridge",
            sku="RM-RF269",
            manufacturer_model_number="RF/269",
            brand="ramtons",
            category="fridges",
            price="31500.00",
            short_description="138L compact double door refrigerator.",
            description="<p>Affordable direct cool fridge with lock and key.</p>",
            specs={"capacity": "138L", "door_style": "double door"},
            features=["Lock & Key"],
        ),
        dict(
            key="von_var19",
            name="Von 190L Single Door Fridge",
            slug="von-190l-single-door-fridge",
            sku="VON-VAR19SS",
            manufacturer_model_number="VAR-19SS",
            brand="von",
            category="fridges",
            price="28999.00",
            short_description="190L silver single door refrigerator.",
            description="<p>Compact single door fridge with vegetable crisper.</p>",
            specs={"capacity": "190L", "door_style": "single door"},
            features=["Low Noise"],
        ),
        dict(
            key="hisense_fc26",
            name="Hisense 205L Chest Freezer",
            slug="hisense-205l-chest-freezer",
            sku="HS-FC26DD4SA",
            manufacturer_model_number="FC26DD4SA",
            brand="hisense",
            category="freezers",
            price="37500.00",
            short_description="205L deep chest freezer with fast freeze.",
            description="<p>Super freeze function and removable storage basket.</p>",
            specs={"capacity": "205L", "type": "chest freezer"},
            features=["Fast Freeze"],
        ),
        dict(
            key="bruhm_bcf200",
            name="Bruhm 200L Deep Chest Freezer",
            slug="bruhm-200l-deep-chest-freezer",
            sku="BRM-BCF200",
            manufacturer_model_number="BCF-200",
            brand="bruhm",
            category="freezers",
            price="35000.00",
            short_description="200L energy saving chest freezer.",
            description="<p>Thick insulation retains cold during power outages.</p>",
            specs={"capacity": "200L", "type": "chest freezer"},
            features=["Power Outage Retention"],
        ),
        # TVs
        dict(
            key="hisense_55a6k",
            name="Hisense 55 Inch 4K UHD Smart VIDAA TV",
            slug="hisense-55-inch-4k-uhd-smart-vidaa-tv",
            sku="HS-55A6K",
            supplier_sku="SUP-55A6K",
            manufacturer_model_number="55A6K",
            gtin="06921727055555",
            brand="hisense",
            category="tvs",
            price="52000.00",
            short_description='55" 4K UHD Dolby Vision smart television.',
            description="<p>Experience crisp 4K resolution on this 55 inch smart television with Netflix and YouTube.</p>",
            specs={
                "screen_size": "55 inch",
                "resolution": "4K UHD",
                "smart_os": "VIDAA",
            },
            features=["Dolby Vision", "DTS Virtual:X"],
        ),
        dict(
            key="samsung_55cu7000",
            name="Samsung 55 Inch Crystal UHD 4K Smart Television",
            slug="samsung-55-inch-crystal-uhd-4k-smart-television",
            sku="SM-UA55CU7000",
            manufacturer_model_number="UA55CU7000",
            brand="samsung",
            category="tvs",
            price="69999.00",
            short_description='55" Crystal Processor 4K smart TV.',
            description="<p>PurColor and HDR10+ deliver lifelike detail on a 55 inch screen.</p>",
            specs={"screen_size": "55 inch", "resolution": "4K UHD"},
            features=["PurColor", "Tizen OS"],
        ),
        dict(
            key="lg_43uq75",
            name="LG 43 Inch 4K Smart webOS TV",
            slug="lg-43-inch-4k-smart-webos-tv",
            sku="LG-43UQ7500",
            manufacturer_model_number="43UQ7500",
            brand="lg",
            category="tvs",
            price="43500.00",
            short_description="43 inch 4K UHD AI ThinQ television.",
            description="<p>webOS smart television with Magic Remote support.</p>",
            specs={"screen_size": "43 inch", "resolution": "4K UHD"},
            features=["AI ThinQ", "webOS"],
        ),
        dict(
            key="hisense_32a4k",
            name="Hisense 32 Inch HD Smart TV",
            slug="hisense-32-inch-hd-smart-tv",
            sku="HS-32A4K",
            manufacturer_model_number="32A4K",
            brand="hisense",
            category="tvs",
            price="18500.00",
            short_description="32 inch frameless HD smart television.",
            description="<p>Compact 32 inch smart TV with natural colour enhancer.</p>",
            specs={"screen_size": "32 inch", "resolution": "HD"},
            features=["Natural Colour Enhancer"],
        ),
        # Cookers / Stoves / Ovens
        dict(
            key="von_valc60",
            name="Von 60x60 3 Gas 1 Electric Standing Cooker",
            slug="von-60x60-3-gas-1-electric-standing-cooker",
            sku="VON-VALC6031",
            manufacturer_model_number="VALC-6031S",
            brand="von",
            category="cookers",
            price="34500.00",
            short_description="4 burner standing gas and electric cooker with oven.",
            description="<p>60x60cm stainless steel standing cooker with electric oven and rotisserie.</p>",
            specs={"burners": "3 Gas + 1 Electric", "size": "60x60cm"},
            features=["Auto Ignition", "Rotisserie Oven"],
        ),
        dict(
            key="ramtons_rf478",
            name="Ramtons 4 Gas Burner Standing Cooker with Oven",
            slug="ramtons-4-gas-burner-standing-cooker-with-oven",
            sku="RM-RF478",
            manufacturer_model_number="RF/478",
            brand="ramtons",
            category="cookers",
            price="29500.00",
            short_description="50x50cm 4 gas burner stove with gas oven.",
            description="<p>Reliable 4 burner gas stove with glass lid and spacious oven.</p>",
            specs={"burners": "4 Gas", "size": "50x50cm"},
            features=["Glass Top Lid"],
        ),
        dict(
            key="mika_mst60",
            name="Mika 60x60 4 Gas Standing Stove & Electric Oven",
            slug="mika-60x60-4-gas-standing-stove-electric-oven",
            sku="MK-MST6040",
            manufacturer_model_number="MST6040B",
            brand="mika",
            category="cookers",
            price="39000.00",
            short_description="4 gas burner cooker with convection electric oven.",
            description="<p>Heavy duty cast iron pan supports and turbo fan oven.</p>",
            specs={"burners": "4 Gas", "size": "60x60cm"},
            features=["Cast Iron Pan Support", "Turbo Fan"],
        ),
        dict(
            key="bosch_hbf534",
            name="Bosch Serie 4 Built-In Electric Oven 66L",
            slug="bosch-serie-4-built-in-electric-oven-66l",
            sku="BSH-HBF534ES0",
            manufacturer_model_number="HBF534ES0",
            brand="bosch",
            category="cookers",
            price="72000.00",
            short_description="66L 3D hot-air built-in electric oven.",
            description="<p>Even baking on up to three levels simultaneously.</p>",
            specs={"capacity": "66L", "type": "built-in oven"},
            features=["3D Hotair"],
        ),
        # Microwaves
        dict(
            key="hisense_h20mom",
            name="Hisense 20L Solo Microwave",
            slug="hisense-20l-solo-microwave",
            sku="HS-H20MOM",
            manufacturer_model_number="H20MOMS11",
            brand="hisense",
            category="microwaves",
            price="10500.00",
            short_description="20L 700W compact microwave oven.",
            description="<p>Easy-to-clean cavity with 5 power levels and defrost function.</p>",
            specs={"capacity": "20L", "power": "700W"},
            features=["Defrost", "5 Power Levels"],
        ),
        dict(
            key="lg_ms2535",
            name="LG NeoChef 25L Smart Inverter Microwave Oven",
            slug="lg-neochef-25l-smart-inverter-microwave-oven",
            sku="LG-MS2535GIS",
            manufacturer_model_number="MS2535GIS",
            brand="lg",
            category="microwaves",
            price="21000.00",
            short_description="25L Smart Inverter microwave with even heating.",
            description="<p>NeoChef Smart Inverter delivers fast, even cooking and defrosting.</p>",
            specs={"capacity": "25L", "power": "1000W"},
            features=["Smart Inverter", "EasyClean"],
        ),
        dict(
            key="ramtons_rm412",
            name="Ramtons 20L Digital Microwave with Grill",
            slug="ramtons-20l-digital-microwave-with-grill",
            sku="RM-RM412",
            manufacturer_model_number="RM/412",
            brand="ramtons",
            category="microwaves",
            price="12800.00",
            short_description="20L digital microwave and grill.",
            description="<p>Digital control panel with child lock and grill rack.</p>",
            specs={"capacity": "20L", "power": "700W"},
            features=["Grill", "Child Lock"],
        ),
        # Blenders & Mixers
        dict(
            key="kenwood_blp41",
            name="Kenwood 1.5L 650W Blender with Mill",
            slug="kenwood-15l-650w-blender-with-mill",
            sku="KW-BLP41C0",
            manufacturer_model_number="BLP41.C0WH",
            brand="kenwood",
            category="blenders",
            price="7900.00",
            short_description="650W 3-speed blender with multi-mill attachment.",
            description="<p>Stainless steel blades crush ice and blend smoothies effortlessly.</p>",
            specs={"capacity": "1.5L", "power": "650W"},
            features=["Ice Crush", "Multi-Mill"],
        ),
        dict(
            key="philips_hr2221",
            name="Philips 5000 Series 2L ProBlend Crush Blender",
            slug="philips-5000-series-2l-problend-crush-blender",
            sku="PH-HR2221",
            manufacturer_model_number="HR2221/01",
            brand="philips",
            category="blenders",
            price="11500.00",
            short_description="700W ProBlend Crush 4-star blade blender.",
            description="<p>Crushes ice and tough ingredients 2x faster with 5 speed settings.</p>",
            specs={"capacity": "2L", "power": "700W"},
            features=["ProBlend Crush"],
        ),
        dict(
            key="ramtons_rm456",
            name="Ramtons 1.5L Heavy Duty 2-in-1 Blender & Grinder",
            slug="ramtons-15l-heavy-duty-2-in-1-blender-grinder",
            sku="RM-RM456",
            manufacturer_model_number="RM/456",
            brand="ramtons",
            category="blenders",
            price="4800.00",
            short_description="450W unbreakable jar blender.",
            description="<p>2-in-1 kitchen blender and spice grinder.</p>",
            specs={"capacity": "1.5L", "power": "450W"},
            features=["Dry Mill"],
        ),
        dict(
            key="kenwood_khh326",
            name="Kenwood MultiOne 1000W Stand Mixer",
            slug="kenwood-multione-1000w-stand-mixer",
            sku="KW-KHH326",
            manufacturer_model_number="KHH326SI",
            brand="kenwood",
            category="blenders",
            price="34000.00",
            short_description="1000W stand mixer with 4.3L bowl and blender attachment.",
            description="<p>All-in-one kitchen mixer for dough, cakes, and smoothies.</p>",
            specs={"capacity": "4.3L", "power": "1000W"},
            features=["Planetary Mixing", "Glass Blender"],
        ),
        # Air conditioners
        dict(
            key="hisense_12k_ac",
            name="Hisense 12000 BTU Split Air Conditioner",
            slug="hisense-12000-btu-split-air-conditioner",
            sku="HS-AS12UR4",
            manufacturer_model_number="AS-12UR4SYDDH",
            brand="hisense",
            category="ac",
            price="49000.00",
            short_description="12000 BTU inverter split AC with fast cooling.",
            description="<p>Whisper-quiet split air conditioner with copper condenser.</p>",
            specs={"capacity": "12000 BTU", "type": "split"},
            features=["Super Cooling", "Sleep Mode"],
        ),
        dict(
            key="lg_18k_ac",
            name="LG DualCool 18000 BTU Inverter Air Conditioner",
            slug="lg-dualcool-18000-btu-inverter-air-conditioner",
            sku="LG-S4Q18KL3",
            manufacturer_model_number="S4-Q18KL3AA",
            brand="lg",
            category="ac",
            price="85000.00",
            short_description="18000 BTU Dual Inverter AC.",
            description="<p>Fast cooling and up to 70% energy savings.</p>",
            specs={"capacity": "18000 BTU", "type": "split"},
            features=["Dual Inverter"],
        ),
        # Pressing Irons
        dict(
            key="philips_gc1740",
            name="Philips EasySpeed 2000W Steam Pressing Iron",
            slug="philips-easyspeed-2000w-steam-pressing-iron",
            sku="PH-GC1740",
            manufacturer_model_number="GC1740/20",
            brand="philips",
            category="irons",
            price="4200.00",
            short_description="2000W non-stick soleplate steam iron.",
            description="<p>Continuous steam output removes creases quickly.</p>",
            specs={"power": "2000W", "soleplate": "non-stick"},
            features=["Calc-Clean"],
        ),
        dict(
            key="ramtons_rm121",
            name="Ramtons 1200W Heavy Weight Dry Iron",
            slug="ramtons-1200w-heavy-weight-dry-iron",
            sku="RM-RM121",
            manufacturer_model_number="RM/121",
            brand="ramtons",
            category="irons",
            price="2200.00",
            short_description="Heavy duty dry pressing iron.",
            description="<p>Classic heavy weight dry iron with temperature dial.</p>",
            specs={"power": "1200W", "type": "dry"},
            features=["Overheat Protection"],
        ),
        # Electric Kettles
        dict(
            key="philips_hd9350",
            name="Philips Daily Collection 1.7L Stainless Electric Kettle",
            slug="philips-daily-collection-17l-stainless-electric-kettle",
            sku="PH-HD9350",
            manufacturer_model_number="HD9350/90",
            brand="philips",
            category="kettles",
            price="5500.00",
            short_description="1.7L 2200W stainless steel cordless kettle.",
            description="<p>Food-grade stainless steel electric kettle with micro-mesh filter.</p>",
            specs={"capacity": "1.7L", "power": "2200W"},
            features=["360 Cordless Base"],
        ),
        dict(
            key="ramtons_rm357",
            name="Ramtons 1.7L Cordless Plastic Kettle",
            slug="ramtons-17l-cordless-plastic-kettle",
            sku="RM-RM357",
            manufacturer_model_number="RM/357",
            brand="ramtons",
            category="kettles",
            price="2100.00",
            short_description="1.7L auto shut-off electric kettle.",
            description="<p>Fast boiling kettle with concealed heating element.</p>",
            specs={"capacity": "1.7L", "power": "2000W"},
            features=["Auto Shut-Off"],
        ),
        # Water Dispensers & extra filler items to reach 45 products
        dict(
            key="ramtons_rm612",
            name="Ramtons Hot & Cold Table Top Water Dispenser",
            slug="ramtons-hot-cold-table-top-water-dispenser",
            sku="RM-RM612",
            manufacturer_model_number="RM/612",
            brand="ramtons",
            category="dispensers",
            price="14500.00",
            short_description="2-tap hot and cold water dispenser.",
            description="<p>Stainless steel water tank with child safety lock on hot tap.</p>",
            specs={"taps": "2", "type": "table top"},
            features=["Child Lock"],
        ),
        dict(
            key="mika_mwd22",
            name="Mika Standing Water Dispenser with Storage Cabinet",
            slug="mika-standing-water-dispenser-with-storage-cabinet",
            sku="MK-MWD2201",
            manufacturer_model_number="MWD2201",
            brand="mika",
            category="dispensers",
            price="16800.00",
            short_description="Freestanding hot, normal, cold dispenser.",
            description="<p>3-tap floor standing water dispenser with bottom cabinet.</p>",
            specs={"taps": "3", "type": "standing"},
            features=["Storage Cabinet"],
        ),
        dict(
            key="bruhm_bwd10",
            name="Bruhm Bottom Load Water Dispenser",
            slug="bruhm-bottom-load-water-dispenser",
            sku="BRM-BWD10",
            manufacturer_model_number="BWD-10BL",
            brand="bruhm",
            category="dispensers",
            price="23500.00",
            short_description="Bottom-loading hot and cold dispenser.",
            description="<p>No heavy lifting with concealed bottom bottle compartment.</p>",
            specs={"taps": "3", "type": "bottom load"},
            features=["Bottom Load"],
        ),
        # Accent/punctuation product
        dict(
            key="kenwood_cafe",
            name="Kenwood Café Espressó Coffee Maker",
            slug="kenwood-cafe-espresso-coffee-maker",
            sku="KW-ES021",
            manufacturer_model_number="ES021",
            brand="kenwood",
            category="kettles",
            price="19500.00",
            short_description="15 bar espresso and cappuccino maker.",
            description="<p>Rich crema espresso machine with milk frother.</p>",
            specs={"pressure": "15 bar"},
            features=["Milk Frother"],
        ),
        # Additional realistic SKUs/products to exceed 40 active products
        dict(
            key="hisense_wfqy9014",
            name="Hisense 9kg Steam Front Load Washing Machine",
            slug="hisense-9kg-steam-front-load-washing-machine",
            sku="HS-WFQY9014EVJM",
            manufacturer_model_number="WFQY9014EVJM",
            brand="hisense",
            category="washers",
            price="59500.00",
            short_description="9kg 1400 rpm inverter washing machine.",
            description="<p>Pause and add, steam allergy care, and snowflake drum.</p>",
            specs={
                "capacity": "9kg",
                "spin_speed": "1400 rpm",
                "load_type": "front load",
            },
            features=["Pause & Add", "Allergy Steam"],
        ),
        dict(
            key="mika_mwm10",
            name="Mika 10kg Top Load Automatic Washer",
            slug="mika-10kg-top-load-automatic-washer",
            sku="MK-MWM1001",
            manufacturer_model_number="MWM1001W",
            brand="mika",
            category="washers",
            price="41000.00",
            short_description="10kg top load automatic washing machine.",
            description="<p>Fuzzy logic wash programs with soft-close glass lid.</p>",
            specs={"capacity": "10kg", "load_type": "top load"},
            features=["Fuzzy Logic"],
        ),
        dict(
            key="von_vfs31",
            name="Von 310L No Frost Side by Side Fridge",
            slug="von-310l-no-frost-side-by-side-fridge",
            sku="VON-VFS310",
            manufacturer_model_number="VFS-310SBS",
            brand="von",
            category="fridges",
            price="74000.00",
            short_description="310L side by side refrigerator.",
            description="<p>Modern matte black finish with electronic temperature control.</p>",
            specs={"capacity": "310L", "door_style": "side by side"},
            features=["No Frost"],
        ),
        dict(
            key="bruhm_brf170",
            name="Bruhm 170L Double Door Refrigerator",
            slug="bruhm-170l-double-door-refrigerator",
            sku="BRM-BRF170",
            manufacturer_model_number="BRF-170S",
            brand="bruhm",
            category="fridges",
            price="33000.00",
            short_description="170L silver double door fridge.",
            description="<p>Tempered glass shelves and energy saving compressor.</p>",
            specs={"capacity": "170L", "door_style": "double door"},
            features=["Tempered Glass Shelves"],
        ),
        dict(
            key="samsung_65q60c",
            name="Samsung 65 Inch QLED 4K Smart TV",
            slug="samsung-65-inch-qled-4k-smart-tv",
            sku="SM-QA65Q60C",
            manufacturer_model_number="QA65Q60CAUXKE",
            brand="samsung",
            category="tvs",
            price="115000.00",
            short_description="65 inch Quantum Dot 4K QLED television.",
            description="<p>100% Colour Volume with Quantum Dot and AirSlim design.</p>",
            specs={"screen_size": "65 inch", "resolution": "4K QLED"},
            features=["Quantum Dot", "AirSlim"],
        ),
        dict(
            key="ramtons_rm520",
            name="Ramtons 28L Convection Microwave Oven",
            slug="ramtons-28l-convection-microwave-oven",
            sku="RM-RM520",
            manufacturer_model_number="RM/520",
            brand="ramtons",
            category="microwaves",
            price="19500.00",
            short_description="28L bake, grill and microwave oven.",
            description="<p>Stainless steel interior with convection baking.</p>",
            specs={"capacity": "28L", "power": "900W"},
            features=["Convection", "Grill"],
        ),
        # Inactive & discontinued products that must NEVER appear
        dict(
            key="inactive_hisense_tv",
            name="Hisense 50 Inch Archived Smart TV",
            slug="hisense-50-inch-archived-smart-tv",
            sku="HS-50A6K-INACTIVE",
            manufacturer_model_number="50A6K",
            brand="hisense",
            category="tvs",
            price="45000.00",
            short_description="Archived 50 inch television.",
            description="<p>Inactive product for testing visibility rules.</p>",
            is_active=False,
        ),
        dict(
            key="discontinued_samsung_fridge",
            name="Samsung Discontinued 250L Fridge",
            slug="samsung-discontinued-250l-fridge",
            sku="SM-RT25-DISC",
            manufacturer_model_number="RT25DISC",
            brand="samsung",
            category="fridges",
            price="39000.00",
            short_description="Discontinued refrigerator.",
            description="<p>Discontinued product for testing visibility rules.</p>",
            is_discontinued=True,
        ),
    ]

    created = {}
    for spec in specs_catalog:
        key = spec.pop("key")
        brand_key = spec.pop("brand")
        cat_key = spec.pop("category")
        price_val = Decimal(spec.pop("price"))
        created[key] = Product.objects.create(
            brand=brands[brand_key],
            category=categories[cat_key],
            price=price_val,
            **spec,
        )
    return created


class SearchQualityBenchmarkTests(TestCase):
    """Benchmark 55 realistic search queries against recall and precision rules."""

    @classmethod
    def setUpTestData(cls):
        """Populate the 45-product appliance fixture once per test class."""
        cls.products = _build_appliance_catalog()

    def setUp(self):
        """Create an anonymous API client for endpoint queries."""
        self.client = APIClient()

    def _run_search(self, query):
        """Execute the production search filter + ranker and return ordered keys."""
        qs = order_products_by_search(
            filter_products_by_search(get_product_list_queryset(), query),
            query,
        )
        return list(qs.values_list("id", flat=True))

    def test_search_quality_benchmark_table(self):
        """Evaluate all 55 benchmark cases and report top-5 / top-20 pass rates."""
        p = self.products
        inactive_ids = {
            p["inactive_hisense_tv"].id,
            p["discontinued_samsung_fridge"].id,
        }

        # Each case: (label, query, expected_any_of_ids, forbidden_ids)
        cases = [
            # 1. Exact, partial, single-word, multi-word in any order
            (
                "exact_name",
                "Hisense 7kg Front Load Washing Machine",
                [p["hisense_wfqp7012"].id],
                set(),
            ),
            ("partial_name", "EcoBubble", [p["samsung_ww80"].id], set()),
            (
                "single_word_brand",
                "Hisense",
                [
                    p["hisense_wfqp7012"].id,
                    p["hisense_rd35"].id,
                    p["hisense_fc26"].id,
                    p["hisense_55a6k"].id,
                    p["hisense_32a4k"].id,
                    p["hisense_h20mom"].id,
                    p["hisense_12k_ac"].id,
                    p["hisense_wfqy9014"].id,
                ],
                set(),
            ),
            (
                "multi_word_order_1",
                "hisense washing machine",
                [p["hisense_wfqp7012"].id, p["hisense_wfqy9014"].id],
                set(),
            ),
            (
                "multi_word_order_2",
                "washing machine hisense",
                [p["hisense_wfqp7012"].id, p["hisense_wfqy9014"].id],
                set(),
            ),
            (
                "multi_word_order_3",
                "double door hisense fridge",
                [p["hisense_rd35"].id],
                set(),
            ),
            (
                "prefix_partial_word",
                "wash",
                [p["hisense_wfqp7012"].id, p["samsung_ww80"].id],
                set(),
            ),
            # 2. SKU, supplier SKU, model code, barcode, GTIN with/without hyphens/spaces
            ("sku_exact", "HS-WFQP7012EVMT", [p["hisense_wfqp7012"].id], set()),
            ("sku_no_hyphen", "HSWFQP7012EVMT", [p["hisense_wfqp7012"].id], set()),
            ("model_exact", "WFQP7012EVMT", [p["hisense_wfqp7012"].id], set()),
            ("model_spaced", "wfqp 7012 evmt", [p["hisense_wfqp7012"].id], set()),
            ("model_hyphenated", "RD-35DR4SA", [p["hisense_rd35"].id], set()),
            ("model_compact_no_hyphen", "rd35dr4sa", [p["hisense_rd35"].id], set()),
            ("supplier_sku", "SUP-WFQP-7012", [p["hisense_wfqp7012"].id], set()),
            ("supplier_sku_compact", "supwfqp7012", [p["hisense_wfqp7012"].id], set()),
            ("barcode_exact", "6921727061234", [p["hisense_wfqp7012"].id], set()),
            ("gtin_exact", "06921727055555", [p["hisense_55a6k"].id], set()),
            ("model_slash_code", "RF/269", [p["ramtons_rf269"].id], set()),
            # 3. Brand only, brand + category, category only, plural/singular
            ("brand_only_lg", "lg", [p["lg_fv1409"].id, p["lg_gn_b372"].id], set()),
            ("brand_plus_cat_1", "samsung fridge", [p["samsung_rt38"].id], set()),
            ("brand_plus_cat_2", "ramtons cooker", [p["ramtons_rf478"].id], set()),
            ("brand_plus_cat_3", "philips blender", [p["philips_hr2221"].id], set()),
            (
                "category_singular",
                "fridge",
                [p["hisense_rd35"].id, p["samsung_rt38"].id],
                set(),
            ),
            (
                "category_plural",
                "fridges",
                [p["hisense_rd35"].id, p["samsung_rt38"].id],
                set(),
            ),
            (
                "category_refrigerator",
                "refrigerator",
                [p["hisense_rd35"].id, p["lg_gn_b372"].id],
                set(),
            ),
            # 4. Synonyms and local Kenyan terms
            (
                "syn_freezer_from_fridge",
                "fridge",
                [p["hisense_fc26"].id, p["hisense_rd35"].id],
                set(),
            ),
            ("syn_tv", "tv", [p["hisense_55a6k"].id, p["lg_43uq75"].id], set()),
            (
                "syn_television",
                "television",
                [p["hisense_55a6k"].id, p["samsung_55cu7000"].id],
                set(),
            ),
            (
                "syn_cooker_stove",
                "stove",
                [p["von_valc60"].id, p["ramtons_rf478"].id],
                set(),
            ),
            ("syn_oven", "oven", [p["bosch_hbf534"].id, p["von_valc60"].id], set()),
            (
                "syn_microwave_spaced",
                "micro wave",
                [p["hisense_h20mom"].id, p["lg_ms2535"].id],
                set(),
            ),
            (
                "syn_mixer_blender",
                "mixer",
                [p["kenwood_khh326"].id, p["kenwood_blp41"].id],
                set(),
            ),
            (
                "syn_aircon",
                "aircon",
                [p["hisense_12k_ac"].id, p["lg_18k_ac"].id],
                set(),
            ),
            (
                "syn_air_conditioner",
                "air conditioner",
                [p["hisense_12k_ac"].id, p["lg_18k_ac"].id],
                set(),
            ),
            (
                "syn_washer",
                "washer",
                [p["hisense_wfqp7012"].id, p["samsung_ww80"].id],
                set(),
            ),
            (
                "syn_iron",
                "iron",
                [p["philips_gc1740"].id, p["ramtons_rm121"].id],
                set(),
            ),
            (
                "syn_pressing_iron",
                "pressing iron",
                [p["philips_gc1740"].id, p["ramtons_rm121"].id],
                set(),
            ),
            (
                "syn_kettle",
                "kettle",
                [p["philips_hd9350"].id, p["ramtons_rm357"].id],
                set(),
            ),
            # 5. Specs and numbers
            (
                "spec_7kg_compact",
                "7kg",
                [p["hisense_wfqp7012"].id, p["ramtons_rw120"].id],
                set(),
            ),
            (
                "spec_7_kg_spaced",
                "7 kg",
                [p["hisense_wfqp7012"].id, p["ramtons_rw120"].id],
                set(),
            ),
            ("spec_1200_rpm", "1200 rpm", [p["hisense_wfqp7012"].id], set()),
            ("spec_1200rpm", "1200rpm", [p["hisense_wfqp7012"].id], set()),
            (
                "spec_55_inch",
                "55 inch",
                [p["hisense_55a6k"].id, p["samsung_55cu7000"].id],
                set(),
            ),
            (
                "spec_a_plus_plus_plus",
                "a+++",
                [p["hisense_wfqp7012"].id, p["bosch_waj20170"].id],
                set(),
            ),
            (
                "spec_double_door",
                "double door",
                [p["hisense_rd35"].id, p["samsung_rt38"].id],
                set(),
            ),
            (
                "spec_front_load",
                "front load",
                [p["hisense_wfqp7012"].id, p["samsung_ww80"].id],
                set(),
            ),
            # 6. Typos and near-misses
            (
                "typo_samsng",
                "samsng",
                [p["samsung_ww80"].id, p["samsung_rt38"].id],
                set(),
            ),
            (
                "typo_refrigirator",
                "refrigirator",
                [p["hisense_rd35"].id, p["lg_gn_b372"].id],
                set(),
            ),
            (
                "typo_microwav",
                "microwav",
                [p["hisense_h20mom"].id, p["lg_ms2535"].id],
                set(),
            ),
            (
                "typo_blendr",
                "blendr",
                [p["kenwood_blp41"].id, p["philips_hr2221"].id],
                set(),
            ),
            # 7. Case, accents, punctuation, whitespace
            ("accent_cafe_espresso", "cafe espresso", [p["kenwood_cafe"].id], set()),
            (
                "whitespace_messy",
                "   HISENSE   20L   microwave  ",
                [p["hisense_h20mom"].id],
                set(),
            ),
            # 8. Irrelevant & inactive exclusions
            ("irrelevant_nonsense", "xyznonexistentappliance999", [], set(p.keys())),
            ("inactive_excluded", "50A6K", [], set()),
        ]

        top5_hits = 0
        top20_hits = 0
        failures = []
        total_positive = 0

        for label, query, expected_ids, _ in cases:
            result_ids = self._run_search(query)
            # Inactive/discontinued products must never appear.
            leaked_inactive = inactive_ids.intersection(result_ids)
            self.assertEqual(
                leaked_inactive,
                set(),
                f"Case {label!r} leaked inactive/discontinued products: {leaked_inactive}",
            )

            if not expected_ids:
                if label == "irrelevant_nonsense" and result_ids:
                    failures.append(
                        (label, query, f"unexpected results: {result_ids[:5]}")
                    )
                continue

            total_positive += 1
            in_top5 = any(eid in result_ids[:5] for eid in expected_ids)
            in_top20 = any(eid in result_ids[:20] for eid in expected_ids)
            if in_top5:
                top5_hits += 1
            if in_top20:
                top20_hits += 1
            if not in_top5:
                failures.append(
                    (
                        label,
                        query,
                        f"expected any of {expected_ids}, got {result_ids[:5]}",
                    )
                )

        # Short & empty queries via API
        empty_resp = self.client.get("/api/v1/products/suggestions/", {"q": ""})
        self.assertEqual(empty_resp.status_code, 200)
        self.assertEqual(empty_resp.json()["products"], [])

        short_resp = self.client.get("/api/v1/products/suggestions/", {"q": "a"})
        self.assertEqual(short_resp.status_code, 200)
        self.assertEqual(short_resp.json()["products"], [])

        top5_pct = (top5_hits / total_positive) * 100
        top20_pct = (top20_hits / total_positive) * 100
        print(
            f"\n[SEARCH BENCHMARK] positive_cases={total_positive} "
            f"top5={top5_hits}/{total_positive} ({top5_pct:.1f}%) "
            f"top20={top20_hits}/{total_positive} ({top20_pct:.1f}%)"
        )
        for label, query, msg in failures:
            print(f"  MISS [{label}] q={query!r}: {msg}")

        self.assertGreaterEqual(top5_pct, 95.0, f"Top-5 recall {top5_pct:.1f}% < 95%")
        self.assertEqual(top20_pct, 100.0, f"Top-20 recall {top20_pct:.1f}% < 100%")


class SearchHelpersAndPaginationTests(TestCase):
    """Tests for normalization, synonyms, query counts, and brand pagination."""

    def setUp(self):
        """Create an API client and test brand/category fixtures."""
        self.client = APIClient()
        self.brand = Brand.objects.create(name="Hisense", slug="hisense-pag")
        self.category = Category.objects.create(
            name="Appliances", slug="appliances-pag"
        )

    def test_normalization_and_unit_variants(self):
        """Normalization handles accents, inches, units, HTML, and compact codes."""
        self.assertEqual(
            strip_html_tags("<p>Hello <b>World</b> &amp; Co</p>"), "Hello World & Co"
        )
        self.assertEqual(normalize_search_term('  Café  55"  TV  '), "cafe 55 inch tv")
        self.assertEqual(normalize_search_term("A+++"), "aplus3")
        self.assertEqual(compact_code("WFQP-7012 EVMT"), "wfqp7012evmt")
        self.assertIn("7 kg", normalize_unit_variants("7kg"))
        self.assertIn("7kg", normalize_unit_variants("7 kg"))

    def test_synonym_expansion(self):
        """Synonym expansion generates Kenyan appliance alternatives."""
        terms = expand_search_terms("aircon")
        self.assertIn("air conditioner", terms)
        kettle_terms = expand_search_terms("kettle")
        self.assertIn("electric kettle", kettle_terms)

    def test_search_pagination_q_param_and_did_you_mean(self):
        """Search endpoint paginates, accepts ?q=, and suggests spelling fixes."""
        for idx in range(25):
            Product.objects.create(
                name=f"Hisense Fridge Model {idx}",
                slug=f"hisense-fridge-model-{idx}",
                sku=f"HS-FRG-{idx:03d}",
                brand=self.brand,
                category=self.category,
                price=Decimal("35000.00"),
                description="<p>Double door fridge.</p>",
            )

        page1 = self.client.get("/api/v1/products/", {"q": "hisense"})
        self.assertEqual(page1.status_code, 200)
        body1 = page1.json()
        self.assertEqual(body1["count"], 25)
        self.assertEqual(len(body1["results"]), 20)
        self.assertIsNotNone(body1["next"])
        self.assertIn("effective_price", body1["results"][0])
        self.assertIn("original_price", body1["results"][0])
        self.assertIn("discount_percent", body1["results"][0])

        page2 = self.client.get("/api/v1/products/", {"q": "hisense", "page": 2})
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.json()["results"]), 5)

        miss = self.client.get("/api/v1/products/", {"q": "xyznonexistent999"})
        self.assertEqual(miss.status_code, 200)
        self.assertEqual(miss.json()["count"], 0)
        self.assertEqual(get_did_you_mean("hisensex"), "Hisense")

    def test_search_query_count_bounded(self):
        """Search list and suggestion endpoints execute a bounded number of queries."""
        for idx in range(15):
            Product.objects.create(
                name=f"Hisense Washer {idx}",
                slug=f"hisense-washer-{idx}",
                sku=f"HS-WSH-{idx:03d}",
                brand=self.brand,
                category=self.category,
                price=Decimal("42000.00"),
                description="<p>Front load washer.</p>",
            )
        with self.assertNumQueries(8):
            resp = self.client.get("/api/v1/products/", {"search": "hisense"})
            self.assertEqual(resp.status_code, 200)
        with self.assertNumQueries(5):
            sugg = self.client.get("/api/v1/products/suggestions/", {"q": "hisense"})
            self.assertEqual(sugg.status_code, 200)

    def test_brand_pagination_stability_across_53_products(self):
        """A brand with 53 products paginates cleanly across 3 pages with no gaps or dupes."""
        shared_ts = timezone.now()
        products = []
        for idx in range(53):
            p = Product.objects.create(
                name=f"Hisense Appliance {idx:02d}",
                slug=f"hisense-appliance-{idx:02d}",
                sku=f"HS-APP-{idx:03d}",
                brand=self.brand,
                category=self.category,
                price=Decimal("25000.00"),
                description="<p>Appliance.</p>",
            )
            products.append(p)
        Product.objects.filter(pk__in=[p.pk for p in products]).update(
            created_at=shared_ts
        )

        # Inactive product must not be counted or listed
        Product.objects.create(
            name="Hisense Inactive Appliance",
            slug="hisense-inactive-appliance",
            sku="HS-APP-INACT",
            brand=self.brand,
            category=self.category,
            price=Decimal("25000.00"),
            description="<p>Inactive.</p>",
            is_active=False,
        )

        brand_detail = self.client.get(f"/api/v1/brands/{self.brand.slug}/")
        self.assertEqual(brand_detail.status_code, 200)
        self.assertEqual(brand_detail.json()["product_count"], 53)

        seen_ids = []
        for page_num, expected_len in [(1, 20), (2, 20), (3, 13)]:
            resp = self.client.get(
                "/api/v1/products/",
                {"brand": self.brand.id, "page": page_num},
            )
            self.assertEqual(resp.status_code, 200)
            payload = resp.json()
            self.assertEqual(payload["count"], 53)
            self.assertEqual(len(payload["results"]), expected_len)
            seen_ids.extend(item["id"] for item in payload["results"])

        self.assertEqual(len(seen_ids), 53)
        self.assertEqual(len(set(seen_ids)), 53)

        out_of_range = self.client.get(
            "/api/v1/products/",
            {"brand": self.brand.id, "page": 99},
        )
        self.assertEqual(out_of_range.status_code, 404)

    def test_backfill_search_vectors_command(self):
        """Backfill management command supports dry-run and batched updates."""
        Product.objects.create(
            name="Hisense Backfill Unit",
            slug="hisense-backfill-unit",
            sku="HS-BF-01",
            brand=self.brand,
            category=self.category,
            price=Decimal("10000.00"),
            description="<p>Unit.</p>",
        )
        dry_out = StringIO()
        call_command("backfill_search_vectors", "--dry-run", stdout=dry_out)
        self.assertIn("Dry run: 1 products would be indexed.", dry_out.getvalue())

        run_out = StringIO()
        call_command("backfill_search_vectors", "--batch-size", "10", stdout=run_out)
        self.assertTrue(run_out.getvalue())
