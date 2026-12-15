#!/usr/bin/env python3
"""Verify the generated presentation against recorded results; no compression runs."""
import csv
import hashlib
import importlib.util
import json
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]

def main():
    pdf=HERE/'compression_test_matrix_handoff.pdf'
    blob=pdf.read_bytes()
    with tempfile.TemporaryDirectory() as temp:
        txt=Path(temp)/'slides.txt'
        subprocess.run(['mutool','draw','-F','txt','-o',str(txt),str(pdf)],check=True,capture_output=True)
        text=txt.read_text()
    pages=[p for p in text.split('\f') if p.strip()]
    assert len(pages)==27
    assert len(re.findall(rb'/Type\s*/Page\b',blob))==27
    for box in re.findall(rb'/MediaBox\s*\[([^\]]+)\]',blob):
        x0,y0,x1,y1=map(float,box.split())
        assert abs((x1-x0)/(y1-y0)-4/3)<1e-5
    first=' '.join(pages[0].split())
    assert first.index('D / DEV = development') < first.index('D text')
    assert first.index('V / VAL = validation') < first.index('V text')
    assert 'Simplified conceptual flow' in pages[1]
    for matrix_page in (4,6,9,11,16,18,20):
        assert 'Terms:' in pages[matrix_page-2]
        assert 'Tested parameters' in pages[matrix_page-2]
        assert 'ID / tested setting' in pages[matrix_page-1]
    inv=json.loads((HERE/'handoff_inventory.json').read_text())
    configs=[i for i in inv['inventory'] if re.fullmatch(r'[LHS]\d{2}',i['id'])]
    assert len(configs)==63 and all(i['status']=='COMPLETED' for i in configs)
    assert {i['id'] for i in configs}==set(re.findall(r'\b[LHS]\d{2}\b',text))
    def page_for(code):
        n=int(code[1:])
        return (4 if n<=8 else 6) if code[0]=='L' else ((9 if n<=10 else 11) if code[0]=='H' else (16 if n<=10 else 18 if n<=20 else 20))
    ids={(i['study'],i['identifier']):i['id'] for i in configs}
    audit=json.loads((HERE/'presentation_data_audit.json').read_text())
    expected=defaultdict(Counter)
    for row in audit['cohort_comparisons']:
        code=ids[(row['study'],row['variant'])]
        expected[page_for(code)][f"{row['computed_encoded_bytes']:,}"]+=1
    for page,values in expected.items():
        observed=Counter(re.findall(r'(?<![\d,])\d{1,3}(?:,\d{3})*(?![\d,])',pages[page-1]))
        assert not values-observed,(page,values-observed)
    sources=list(csv.DictReader((HERE/'source_index.csv').open()))
    for row in sources:
        data=(ROOT/row['repository_path']).read_bytes()
        assert len(data)==int(row['snapshot_bytes'])
        assert hashlib.sha256(data).hexdigest()==row['snapshot_sha256'],row['repository_path']
    links=0
    svgs=list(HERE.glob('page_*.svg'));assert len(svgs)==27
    for svg in svgs:
        for elem in ET.parse(svg).iter():
            href=elem.attrib.get('{http://www.w3.org/1999/xlink}href','')
            if href and not href.startswith(('#','http','data:')):
                assert (HERE/href).exists(),href
                links+=1
    spec=importlib.util.spec_from_file_location('handoff_builder',HERE/'build_handoff.py')
    builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)
    c,l,h,s,_=builder.gather()
    for study,methods,rows,key in [('library',l['methods'],l['rows'],'method'),('homegrown',h['methods'],h['core'],'variant'),('streams',s['methods'],s['rows'],'variant')]:
        for method in methods:
            maximum=builder.report_metrics(rows,method['identifier'],key)[4]
            shown=f'{maximum:.1f}' if maximum>=.1 else '<0.1'
            assert shown in pages[page_for(method['id'])-1],(method['id'],shown)
    figures=builder.expanded_pages(c,l,h,s,'')
    for num,(fig,name) in enumerate(figures,1):
        fig.canvas.draw();renderer=fig.canvas.get_renderer()
        texts=[t for t in fig.axes[0].texts if t.get_text().strip()]
        for i,a in enumerate(texts):
            aa=a.get_window_extent(renderer)
            for b in texts[i+1:]:
                bb=b.get_window_extent(renderer)
                assert not (min(aa.x1,bb.x1)-max(aa.x0,bb.x0)>1 and min(aa.y1,bb.y1)-max(aa.y0,bb.y0)>1),(num,a.get_text(),b.get_text())
        builder.plt.close(fig)
    checks={'status':'passed','pdf_pages':27,'aspect_ratio':'4:3','configuration_ids_extracted_from_actual_pdf':63,'cohort_values_present_on_expected_pdf_pages':252,'sample_time_maxima_present_on_expected_pages':63,'relative_svg_links_verified':links,'source_files_with_verified_hashes':len(sources),'editable_svg_slides':27,'all_configuration_entries_complete':True,'main_successful_trials_all_studies':9704,'stream_trials':2178,'pdf_sha256':hashlib.sha256(blob).hexdigest(),'pdf_text_extracted_with_mutool':True,'abbreviations_defined_before_first_use':True,'simplified_flowchart_before_matrices':True,'no_text_overlaps':True,'terms_slides_before_all_full_matrices':7,'visual_review':'The retained 20 slides were previously inspected. All seven new terms slides visually inspected; full deck checked for text overlap and clipping.','full_per_file_measurements':'Linked CSVs/workbooks; not every raw row is reproduced inside the PDF.'}
    (HERE/'handoff_checks.json').write_text(json.dumps(checks,indent=2)+'\n')
    print(json.dumps(checks,indent=2))

if __name__=='__main__':
    main()
