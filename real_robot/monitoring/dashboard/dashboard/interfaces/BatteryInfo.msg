string IDLE=idle
string CHARGING=charging
string DISCHARGING=discharging
string FULL=full

string    charge_status                #充放电状态
float32   voltage                      #电池总电压
float32   current                      #电池总电流
float32   temperature                  #电池温度
float32   maxdifvol                    #最大压差
float32   batsoc                       #电池总容量
float32   remainchargetime             #剩余充电时间
uint16    healthstatus                 #健康状态
float32   remainuselife                #电池剩余寿命(循环周期数)
string    sn                           #电池sn号
float32   pack_voltage                 #pack电压
#Bit0：永久性故障，0无故障，1有故障
#Bit1：满充，0未满充，1已满充
#Bit2：充电器是否连接，0未连接，1已连接
#Bit3：电池在位，0不在位，1在位
#Bit4：充电MOS状态，0关管，1开管
#Bit5：放电MOS状态，0关管，1开管
#Bit6：预放MOS状态，0关管，1开管
uint8     status                       #电池状态标志
