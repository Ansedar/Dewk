
class Worker(object):
    signal_running = pyQtSignal(bool)
    signal_progress = pyQtSignal(float)
    signal_return = pyQtSignal(int)
    def start_work(self):
        signal_runing.emit(True)
        for data in total:
            workDone = doWork(1, 3)
            signal_progress.emit(total/100*workDoneAmount)
            workdoneAmount.join('')
        signal_return.emit(workdoneamount)
        signal_running.emit(False)
    
    def doWork(self, x, y):
        return x + y
        
        
 if __name__ == "__main__":
    
    onClick