from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from typing import List
import cv2
import numpy as np

from startrails.lib.util import applyMask, imwrite, Observable
from startrails.lib.file import InputFile


class ExportMaskedImages(Observable):

    def exportMaskedImages(self, srcFiles: List[InputFile], outputDir, *, region_mask: np.ndarray | None = None):
        def process_file(file: InputFile) -> None:
            self.exportMaskedImage(file, outputDir, region_mask=region_mask)

        with ThreadPoolExecutor() as executor:
            self.startJob(len(srcFiles))
            futures = {executor.submit(process_file, file): file for file in srcFiles}
            for future in as_completed(futures):
                future.result()
                self.updateJob(1)
                if self.shouldInterrupt():
                    for f in futures:
                        f.cancel()
                    executor.shutdown(wait=False, cancel_futures=True)
                    break

    def exportMaskedImage(self, file: InputFile, outputDir, *, region_mask: np.ndarray | None = None):
        masks = file.streaksMasks + file.streaksManualMasks
        img = applyMask(cv2.imread(file.path), masks, region_mask=region_mask)
        basename = os.path.basename(file.path)
        outFileName = "{}/masked_{}".format(outputDir, basename)
        imwrite(outFileName, img)
