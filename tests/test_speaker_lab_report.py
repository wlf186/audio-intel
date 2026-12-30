from scripts.report_speaker_lab import SPLITS, gates


def test_deployment_requires_all_datasets_and_defined_rates():
    baseline = dict(der=.2, recall=.6, clean_recall=.6)
    perfect = dict(der=.16, recall=.7, clean_recall=.6, count_error=1, precision=.98, far=.01)
    report = {key: [baseline, baseline, perfect.copy()] for key in SPLITS}
    report['stability'] = [{}, {}, dict(agreement=.99)]
    assert not gates(report)
    report['mandarin'][2]['precision'] = None
    report['cross_session'][2]['far'] = None
    report['validation'][2]['clean_recall'] = .54
    report['stability'][2]['agreement'] = .98
    assert len(gates(report)) == 4
