"""Три диаграммы из сохранённой разметки; matplotlib требуется только здесь."""
import csv
from collections import Counter
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'results'/'charts'
OUT.mkdir(parents=True,exist_ok=True)
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,'axes.spines.right':False})


def read(name):
    with (ROOT/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


def metric_chart(field,title,name):
    rows=[r for r in read('data/responses.csv') if r['run']=='1' and r['status']=='ok']
    fig,ax=plt.subplots(figsize=(9,3.7))
    for offset,system,label,color in [(-.18,'chatgpt','ChatGPT','#27658c'),(.18,'perplexity','Perplexity','#d0882e')]:
        for x,branded in enumerate([True,False]):
            block=[r for r in rows if r['system']==system and r['query_id'].startswith('N')==branded]
            n=len(block);k=sum(int(r[field]) for r in block);value=100*k/n if n else 0
            ax.bar(x+offset,value,width=.32,color=color,label=label if x==0 else None)
            ax.text(x+offset,value+3,f'{k}/{n}\n{value:.1f}%' if n else 'н/д',ha='center',va='bottom',fontsize=10)
    ax.set_xticks([0,1],['Брендовые','Небрендовые'])
    ax.set_ylim(0,125);ax.set_yticks([0,25,50,75,100]);ax.set_ylabel('Доля успешных ответов, %')
    ax.set_title(title,pad=15);ax.legend(loc='upper right',frameon=False)
    ax.grid(axis='y',alpha=.15);ax.set_axisbelow(True)
    fig.text(.5,.015,'Основная серия. Подпись: числитель / успешные ответы сегмента.',ha='center',fontsize=9)
    fig.tight_layout(rect=(0,.06,1,1));fig.savefig(OUT/name,dpi=180);plt.close(fig)


def coverage():
    rows=read('results/coverage.csv');fig,ax=plt.subplots(figsize=(9,3.7))
    for y,system in enumerate(['chatgpt','perplexity']):
        counts=Counter(r['state'] for r in rows if r['system']==system);left=0
        for state,color,label in [('ok','#397b69','Получен ответ'),('unavailable','#d0882e','Лимит сервиса'),('not_run_quota','#d2d7dc','Не отправлялся после лимита')]:
            count=counts[state]
            ax.barh(y,count,left=left,color=color,label=label if y==1 else None,height=.48)
            if count:ax.text(left+count/2,y,str(count),ha='center',va='center',color='white' if state=='ok' else 'black',fontsize=11)
            left+=count
    ax.set_yticks([0,1],['ChatGPT','Perplexity']);ax.invert_yaxis();ax.set_xlim(0,25)
    ax.set_xlabel('Наблюдения из плана: 20 основных и 5 повторных на сервис')
    ax.set_title('Выполнение плана из 50 наблюдений');ax.legend(loc='upper center',bbox_to_anchor=(.5,-.24),ncol=3,frameon=False,fontsize=9)
    fig.tight_layout(rect=(0,.06,1,1));fig.savefig(OUT/'coverage.png',dpi=180);plt.close(fig)


if __name__=='__main__':
    metric_chart('brand_mentioned','Упоминания Effective','mentions.png')
    metric_chart('brand_cited','Подтверждённое цитирование официальной страницы','citations.png')
    coverage()
    print(OUT)
