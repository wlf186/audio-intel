import pytest

from audio_intel.optimization_joint_claims import source_window_concern


@pytest.mark.parametrize(('source', 'candidate', 'flag'), [
    ('们那个项目需要开会。', '我们项目需要开会。', True),
    ('们之前说的那个方案。', '他们之前说的方案。', True),
    ('他们之前说的那个方案。', '他们之前说的方案。', False),
    ('们原来定的安排。', '原来定的安排。', False),
    ('周五那个培训在哪里？可能线上。', '培训在周五吗？可能线上。', True),
    ('这项检修由谁负责？', '这项检修几点开始？', True),
    ('在哪里？', '请确认会议地点。', False),
    ('会议是在哪里？', '线上还是线下？', False),
    ('会议是在哪里？', '定在成都还是重庆？', False),
    ('要在哪些方面配合？', '如何配合？', False),
    ('明天在哪里上课？', '明天在哪儿上课？', False),
    ('他在哪里工作我不清楚。', '我不清楚他的工作地点。', False),
    ('何时发货？', '确认发货时间。', False),
    ('先看图。这条路在哪儿呢？这条路在这里。', '先看图。这条路在这儿。', False),
    ('展馆在哪里？展馆在成都。', '展馆在成都。', False),
    ('展馆在哪里？展馆在成都。', '展馆在重庆。', True),
    ('展馆在哪里？总部在成都。', '展馆在成都。', True),
    ('展馆在哪里？展馆可能在成都。', '展馆在成都。', True),
    ('他在哪里？他在成都。', '我们在成都。', True),
    ('展馆在哪里？展馆在上海。分馆在哪里？', '展馆在上海。', True),
])
def test_source_window_questions_and_speaker(source, candidate, flag):
    assert bool(source_window_concern(source, candidate)) == flag
