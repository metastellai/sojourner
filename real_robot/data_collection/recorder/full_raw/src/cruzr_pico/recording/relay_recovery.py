"""Rate-limit reconnects without ever granting a data/control readiness bypass."""
class RelayBackoff:
    def __init__(self):self.failures={};self.next_attempt={}
    def failed(self,key,now):
        n=self.failures.get(key,0)+1;self.failures[key]=n
        delay=min(60,2**min(n,6));self.next_attempt[key]=now+delay
        return delay
    def allowed(self,key,now):return now>=self.next_attempt.get(key,0)
    def healthy(self,key):self.failures.pop(key,None);self.next_attempt.pop(key,None)
