#!/usr/bin/env python3
"""Export local measurements only; no network calls, keys, or inferred AI timings."""
import argparse
import json
import unicodedata
from pathlib import Path


def accuracy(analysis, annotation):
    """Explicit raw OCR field path plus ground truth; never use title candidates implicitly."""
    if not annotation:
        return None
    predicted = analysis
    try:
        for key in annotation['text_path']:
            predicted = predicted[key]
        truth = annotation['ground_truth']
    except (KeyError, IndexError, TypeError):
        return None
    if not isinstance(predicted, str) or not isinstance(truth, str) or not truth:
        return None
    predicted, truth = (unicodedata.normalize('NFC', v) for v in (predicted, truth))
    # Two-row Levenshtein distance. Whitespace/punctuation are retained.
    previous = list(range(len(truth)+1))
    for i, char in enumerate(predicted, 1):
        current = [i]
        for j, target in enumerate(truth, 1):
            current.append(min(current[-1]+1, previous[j]+1, previous[j-1]+(char!=target)))
        previous = current
    return dict(exact_match=predicted==truth, character_error_rate=previous[-1]/len(truth),
                reference_characters=len(truth), normalization='NFC; whitespace and punctuation retained',
                text_path=annotation['text_path'])


def export(directory, annotations=None):
    directory = Path(directory)
    review_file = directory / 'sessions' / 'ai-review-state.json'
    review = json.loads(review_file.read_text()).get('images', {}) if review_file.exists() else {}
    rows = []
    for path in sorted(directory.glob('IMG-*.json')):
        job = json.loads(path.read_text())
        measurement = job.get('measurement') or {}
        analysis = review.get(job['image_id'], {})
        rows.append(dict(image_id=job['image_id'], captured_at=job.get('captured_at'),
                         session_id=job.get('scan_session_id'), slot_id=job.get('slot_id'),
                         sha256=job.get('sha256'), resolution=[job.get('width'), job.get('height')],
                         capture_success=job.get('capture_ok'), transfer_success=job.get('state')=='uploaded',
                         state=job['state'], measurement=measurement,
                         quality_retry_of=job.get('quality_retry_of'), review_link=job.get('review_link'),
                         quality_override=job.get('quality_override',False),
                         recapture_count=measurement.get('recapture_count'),
                         ocr_status=analysis.get('ocr_status'), ocr_result=analysis.get('analysis'),
                         ai_timing=analysis.get('timing'), ocr_accuracy=accuracy(analysis.get('analysis'), (annotations or {}).get(job['image_id'])),
                         accuracy_reason=None if accuracy(analysis.get('analysis'), (annotations or {}).get(job['image_id'])) is not None else 'No paired ground truth or documented raw OCR text supplied'))
    failures_file = directory / 'measurements' / 'failures.jsonl'
    failures = [json.loads(line) for line in failures_file.read_text().splitlines() if line] if failures_file.exists() else []
    return dict(schema_version=1, records=rows, failed_attempts=failures,
                timing_note='receipt_to_terminal_observed includes queue, processing and polling; analysis_seconds and detection delay remain null without documented server timestamps')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--annotations', type=Path, help='JSON image_id -> {text_path: [keys/indices], ground_truth: text}')
    args = parser.parse_args()
    annotations = json.loads(args.annotations.read_text()) if args.annotations else None
    # Never overwrite a prior experiment export.
    with args.output.open('x', encoding='utf-8') as handle:
        json.dump(export(args.directory, annotations), handle, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    main()
