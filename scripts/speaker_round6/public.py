from .run import D,R,sys,refs,idle,c,np,json,reference,cluster,evaluate_row

def public(n):
    dest = D/(n+'.pub')
    if dest.exists():
        return
    idle()
    x = c.read(R/(n+'.wav'))
    wet = R/(n+'.enh.wav')
    y = c.read(wet) if wet.exists() else None
    templates = refs(n)[:3]
    z = dict(np.load(R/(n+'.npz')))
    truth = reference(n)
    start = 101 if n.startswith('MTG') else 361 if n.startswith('R') else 0
    row = cluster(x,z,'V')
    b = cluster(x,z,'B')
    cache = {}
    out = {k:evaluate_row(b if k=='B' else row,truth,x,y,templates,k,cache,start)
           for k in ['V','A','B','C','E','ACE','gain','hp']}
    c.save(dest,out)
    print(n,flush=True)

if __name__=='__main__':
    g = json.loads((R/'split.json').read_text())['groups']
    names = sum([g[k] for k in ['chinese','large','small','english','stress','mix']],[])
    for n in names[int(sys.argv[1])::int(sys.argv[2])]:
        public(n)
