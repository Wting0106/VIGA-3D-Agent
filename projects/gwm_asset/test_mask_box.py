import unittest
from .mask_box import correct,projected_ratio
class MaskBoxTest(unittest.TestCase):
    def view(self,i,pos,width=.4):
        v={'index':i,'position':pos,'distance':4.,'hard_reject_reasons':[],'stats':{'touches_border':False}}
        ratio=projected_ratio(width,.2,1.2,v);v['stats']['bbox_xyxy']=[0,0,ratio*400,400];return v
    def test_recovers_width_preserves_depth_height(self):
        camera={'object_lwh':[.2,.8,1.2]};views=[self.view(0,[1,0,0]),self.view(1,[.9,.43,0])]
        result,report=correct(camera,views)
        self.assertAlmostEqual(result['object_lwh'][1],.4,places=6);self.assertTrue(report['pass']);self.assertEqual(camera['object_lwh'],[.2,.8,1.2]);self.assertEqual(result['object_lwh'][::2],[.2,1.2])
    def test_conflicting_views_block(self):
        _,r=correct({'object_lwh':[.2,.8,1.2]},[self.view(0,[1,0,0],.3),self.view(1,[1,0,0],.9)])
        self.assertFalse(r['pass'])
    def test_exclusions_and_no_eligible(self):
        _,r=correct({'object_lwh':[.2,.8,1.2]},[self.view(0,[1,0,0]),self.view(1,[1,0,0],.9)],[1]);self.assertEqual(r['used_views'],[0])
        with self.assertRaises(ValueError):correct({'object_lwh':[.2,.8,1.2]},[self.view(0,[1,0,0])],[0])
if __name__=='__main__':unittest.main()
