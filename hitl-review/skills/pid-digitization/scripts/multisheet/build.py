import json,csv,pandas as pd
m=json.load(open('model/model.json'))
N=[n for n in m['nodes']]
def rows(kinds):
    out=[]
    for n in N:
        if n['kind'] in kinds:
            a=n['attributes'] if isinstance(n['attributes'],dict) else {}
            out.append(dict(sheet=n['sheet'],id=n['id'],tag=n['tag'],type=n['type'],status=n['status'],hold_reason=n['hold_reason'],confidence=n.get('confidence',''),bbox_px=n.get('bbox_px'),**{k:(json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v) for k,v in a.items()}))
    return pd.DataFrame(out)
eq=rows(['equipment']); ins=rows(['instrument','instrument annotation']); va=rows(['valve'])
sp=rows(['special','nozzle','offpage','spec_break'])
ln=pd.read_csv('lines/lines.csv',dtype=str)
ho=pd.read_csv('model/holds.csv',dtype=str)
for name,df in [('equipment_list',eq),('instrument_list',ins),('valve_list',va),('special_items_list',sp),('line_list',ln),('hold_list',ho)]:
    df.to_csv(f'deliver/{name}.csv',index=False,encoding='utf-8-sig')
with pd.ExcelWriter('deliver/14780-8120-25-25-0002_0003_lists.xlsx') as w:
    for name,df in [('Equipment',eq),('Instruments',ins),('Valves',va),('Specials',sp),('Lines',ln),('HOLD',ho)]: df.to_excel(w,sheet_name=name,index=False)
import shutil; shutil.copy('model/model.json','deliver/connectivity_model.json'); shutil.copy('model/edges.csv','deliver/edges.csv')
print(len(eq),len(ins),len(va),len(sp),len(ln),len(ho))
