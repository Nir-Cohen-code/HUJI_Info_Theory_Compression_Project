"""Readable format metadata; no media decoding or compression libraries."""
import csv
from pathlib import Path
from .transforms import wav_region, image_region, y4m_regions

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    rows = []
    for original in csv.DictReader((HERE / 'datasets.csv').open()):
        row = dict(original)
        data = (ROOT / row['path']).read_bytes()
        row.update(format='opaque/original bytes', width='', height='', frames='',
                   sample_bits='', channels='', pixel_layout='')
        audio = wav_region(data)
        image = image_region(data)
        video = y4m_regions(data)
        if audio:
            start, count, unit, channels = audio
            row.update(format='WAV integer PCM', sample_bits=8*unit,
                       channels=channels, frames=count//(unit*channels))
        elif image:
            start, count, stride, step = image
            if data[:2] == b'BM':
                width = int.from_bytes(data[18:22], 'little', signed=True)
                row.update(format='BMP uncompressed', width=width,
                           height=count//stride, pixel_layout=f'{step}-byte pixels; {stride}-byte padded rows')
            else:
                row.update(format='PNM '+data[:2].decode(), width=stride//step,
                           height=count//stride, pixel_layout='RGB' if step==3 else 'grayscale')
        elif video:
            first = video[0][0]
            row.update(format='Y4M raw', width=first[2], height=first[1]//first[2],
                       frames=len(video), pixel_layout=str(len(video[0]))+' plane(s) per frame')
        rows.append(row)
    with (HERE / 'input_metadata.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print('Described', len(rows), 'inputs without decoding opaque media')


if __name__ == '__main__':
    main()
