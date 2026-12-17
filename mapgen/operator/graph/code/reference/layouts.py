import json,struct
from pathlib import Path
from graph2 import H,N,E,P,MH,G,PAT,ID,CH,C,I,A,OH,O
spec=[('NTG2.header',H,'magic:4s major:B minor:B header_bytes:H lat10:h lon10:h node_count:I edge_count:I shape_point_count:I name_pool_bytes:I reserved:I'),('NTG2.node',N,'osm_node_id:Q lat_e6:i lon_e6:i first_edge:I edge_count:I'),('NTG2.edge',E,'edge_id:Q osm_way_id:Q original_i0:I original_i1:I to_node_id:Q to_lat10:h to_lon10:h length_m:I speed_kmh:B road_class:B flags:B surface:B priority:B curvature:B base_access_mask:B base_destination_mask:B shape_first:I shape_count:I name_offset:I name_length:I reserved:I'),('NTG2.point',P,'lat_e6:i lon_e6:i'),('NTM2.header',MH,'magic:4s major:B minor:B header_bytes:H group_count:I pattern_count:I edge_ref_count:I reserved0:I reserved1:I reserved2:I'),('NTM2.group',G,'osm_relation_id:Q group_id:I condition_id:I vehicle_mask:B kind:B reserved:H first_pattern:I pattern_count:I'),('NTM2.pattern',PAT,'first_edge_ref:I edge_count:I'),('edge_ref',ID,'edge_id:Q'),('NTC2.header',CH,'magic:4s major:B minor:B header_bytes:H condition_count:I interval_count:I access_rule_count:I coverage_start_utc:q coverage_end_utc:q reserved:I'),('NTC2.condition',C,'condition_id:I kind:I first_interval:I interval_count:I'),('NTC2.interval',I,'start_utc:q end_utc:q'),('NTC2.access',A,'edge_id:Q condition_id:I vehicle_mask:B effect:B reserved:H'),('NTO2.header',OH,'magic:4s major:B minor:B header_bytes:H lat10:h lon10:h shortcut_count:I edge_ref_count:I reserved0:I reserved1:I reserved2:I'),('NTO2.shortcut',O,'from_node:Q to_node:Q first_edge_ref:I edge_count:I')]
types={'4s':'ascii[4]','B':'u8','H':'u16','I':'u32','Q':'u64','h':'i16','i':'i32','q':'i64'}; layouts={}
for key,fmt,fields in spec:
    offset=0; fs=[]; codes=[]
    for field in fields.split():
        n,c=field.split(':');size=struct.calcsize('<'+c);fs.append({'name':n,'type':types[c],'offset':offset,'bytes':size});offset+=size;codes.append(c)
    assert fmt.format=='<'+''.join(codes) and fmt.size==offset,(key,fmt.format,codes)
    layouts[key]={'bytes':offset,'struct':fmt.format,'fields':fs}
root=Path(__file__).resolve().parents[1]; (root/'layouts.json').write_text(json.dumps({'contract':'apex-map-d1-graph/2.0','endianness':'little','layouts':layouts},indent=2)+'\n')
print('PASS',len(layouts),'binary layouts and offsets')
