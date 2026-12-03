from woodagain.revisit_limits.limits_rules import verification_budget
from tests import Workspace


def course_row(key, label, *, tags=('木作', '旧料'), tools=('hand-saw', 'square'),
               materials=('frame', 'hardwood'), seats=4, facilitator='xiong'):
    return {
        'audience': ['reader', 'reviewer'],
        'body': '木作旧料相框使用手锯和直角尺，必须剔除订书钉，清理工作台计入课时。',
        'closes': 1796205600,
        'fields': {
            'facilitator': facilitator,
            'free_seats': seats,
            'hours': 2,
            'materials': list(materials),
            'skill': 1,
            'tools': list(tools),
        },
        'group': 'north',
        'key': key,
        'label': label,
        'market': 'studio',
        'opens': 1796173200,
        'revision': 1,
        'tags': list(tags),
    }


def notice_row(key):
    # 不含课程热门词的可见班：可被补缺，不会被文字召回命中。
    row = course_row(key, '归档索引移交登记', tags=('register-bridge',),
                     tools=('mallet', 'square'), materials=('box', 'hardwood'),
                     facilitator='meng')
    row['body'] = '文号互查与回执底稿'
    return row


class TestVerificationBudget(Workspace):
    def install_rows(self, rows):
        self.desk.stage({'batch': 'budget-feed', 'rows': rows})
        return self.desk.release({'batch': 'budget-feed', 'expected': 0,
                                  'aliases': self.case['aliases'], 'at': self.at})

    def query(self, *, limit, request='budget-query'):
        return self.desk.lookup({**self.case['normal'], 'limit': limit, 'request': request,
                                 'at': self.at}, self.reader)

    def test_shared_budget_truncates_deep_candidates(self):
        # 热门词把大量班次推入融合候选，核验预算耗尽即截断，只交付已核实的班。
        self.install_rows([course_row(f'desk-{i:02d}', f'相框裁切组{i}') for i in range(12)])
        result = self.query(limit=2)
        budget = verification_budget(2)
        self.assertEqual(budget, 8)
        metrics = result['metrics']
        self.assertEqual(metrics['truncated'], 12 - budget)
        self.assertEqual(metrics['considered'], budget)
        self.assertEqual(metrics['considered'], metrics['eligible'] + metrics['withheld'])
        self.assertEqual(metrics['rendered'], 2)
        self.assertEqual(len(result['rows']), 2)
        self.assertEqual(result['business_checks']['practice_seat']['verification_budget'], budget)
        self.assertEqual(result['business_checks']['practice_seat']['truncated_candidates'], 4)

    def test_exhausted_budget_leaves_backfill_untouched(self):
        # 命中候选吃光预算时不再补缺，只交付已核实的班（此处全部不可报）。
        rows = [course_row(f'desk-{i:02d}', f'相框裁切组{i}', tools=('chisel',)) for i in range(12)]
        rows.append(notice_row('notice-01'))
        self.install_rows(rows)
        result = self.query(limit=2)
        self.assertEqual(result['status'], 'insufficient_evidence')
        self.assertEqual(result['rows'], [])
        self.assertEqual(result['metrics']['truncated'], 4)
        self.assertEqual(result['metrics']['backfilled'], 0)
        self.assertEqual(result['filters'], {'MATERIAL_OR_TOOL_UNAVAILABLE': 8})

    def test_non_hit_bookable_classes_fill_up_to_limit(self):
        # 文字召回有命中却凑不齐可报班时，额度内用未命中的可报班补缺，凑齐即停。
        rows = [course_row('desk-a', '相框裁切组')]
        rows.extend(notice_row(f'notice-{i:02d}') for i in range(5))
        self.install_rows(rows)
        result = self.query(limit=3)
        self.assertEqual([row['key'] for row in result['rows']], ['desk-a', 'notice-00', 'notice-01'])
        extra = result['rows'][1]
        self.assertEqual(extra['sources'], [])
        self.assertEqual(extra['matched'], [])
        self.assertTrue(extra['details']['backfill'])
        self.assertEqual(extra['reason'], 'SESSION_SUGGESTED')
        metrics = result['metrics']
        self.assertEqual(metrics['backfilled'], 2)
        self.assertEqual(metrics['considered'], 3)
        self.assertEqual(metrics['truncated'], 0)
        self.assertEqual(result['business_checks']['practice_seat']['backfill_suggestions'], 2)

    def test_backfill_candidates_pass_the_same_exposure_cap(self):
        # 补缺班同样受曝光上限约束，到上限的班不补。
        self.install_catalog()
        self.install_observations()
        for receipt in ('fill-1', 'fill-2'):
            self.desk.update({'event': receipt, 'kind': 'exposure', 'target': 'work-notice',
                              'revision': 1, 'at': self.at - 100,
                              'data': {'arm': 'guest-a', 'propensity': 0.5, 'receipt': receipt}})
        result = self.query(limit=6)
        self.assertEqual([row['key'] for row in result['rows']], ['desk-b', 'desk-a'])
        self.assertEqual(result['metrics']['backfilled'], 0)
        self.assertEqual(result['filters'], {'RECENT_EXPOSURE_LIMIT': 1})

    def test_suspended_class_is_no_longer_backfilled(self):
        # 停课后，失效的补选班不再推荐。
        self.install_catalog()
        self.install_observations()
        first = self.query(limit=6, request='before-suspension')
        self.assertIn('work-notice', {row['key'] for row in first['rows']})
        self.desk.update({'event': 'suspend-notice', 'kind': 'block', 'target': 'work-notice',
                          'revision': 1, 'at': self.at + 30, 'data': {}})
        after = self.query(limit=6, request='after-suspension')
        self.assertNotIn('work-notice', {row['key'] for row in after['rows']})
        self.assertEqual(after['metrics']['backfilled'], 0)
        self.assertEqual(after['metrics']['indexed'], 2)

    def test_schedule_revision_retires_stale_backfill(self):
        # 课表改版后，失效的补选班不再推荐。
        self.install_catalog()
        self.install_observations()
        first = self.query(limit=6, request='before-revision')
        self.assertIn('work-notice', {row['key'] for row in first['rows']})
        self.desk.stage({'batch': 'retire-notice',
                         'rows': [{'key': 'work-notice', 'revision': 2, 'withdraw': True}]})
        self.desk.release({'expected': 1, 'batch': 'retire-notice', 'at': self.at + 60})
        after = self.query(limit=6, request='after-revision')
        self.assertEqual(after['edition'], 2)
        self.assertEqual([row['key'] for row in after['rows']], ['desk-b', 'desk-a'])
        self.assertEqual(after['metrics']['backfilled'], 0)
