import usb.core as uc
import usb.util as uu
import usb.backend.libusb1 as ubl
import usb.backend as ubi
import wmi

backend = ubl.get_backend(
    find_library=lambda x: r"C:\Users\sanan\AppData\Local\Programs\Python\Python311\Lib\site-packages\usb1\libusb-1.0.dll"
)
    
def findUSBSerialAdapter():
    
    wmiwmi = wmi.WMI()
    result = {
        'VendorID':0,
        'ProductID':0
    }
    for dev in wmiwmi.Win32_PnPEntity():
        if dev.pnpclass == 'Ports':
            if dev.pnpdeviceid.split('\\')[0] == 'USB':
                mydev = dev
                result['VendorID'] = int(
                    mydev.hardwareid[1].split('&')[0].split('_')[1],
                    16)
                result['ProductID'] = int(
                    mydev.hardwareid[1].split('&')[1].split('_')[1],
                    16)
    return result

def getMyUSBDevice(VendorID, ProductID):
    myDevice = uc.find(idVendor=VendorID, idProduct=ProductID)

    if myDevice is None:
        print('crap')
    else:
        print(myDevice)

    device_re = re.compile(b"Bus\s+(?P<bus>\d+)\s+Device\s+(?P<device>\d+).+ID\s(?P<id>\w+:\w+)\s(?P<tag>.+)$", re.I)
    df = subprocess.check_output("powershell.exe Get-PnpDevice -PresentOnly | Where-Object { $_.Class -match 'USB' -AND $_.InstanceId -match '^USB'} | select Status,Class,FriendlyName,InstanceId,Manufacturer | Sort-Object -Property InstanceId | ft -AutoSize")
    devices = []
    for i in df.split(b'\n'):
        if i:
            info = device_re.match(i)
            if info:
                dinfo = info.groupdict()
                dinfo['device'] = '/dev/bus/usb/%s/%s' % (dinfo.pop('bus'), dinfo.pop('device'))
                devices.append(dinfo)
                in
    print(devices)
    
myUSBSA = findUSBSerialAdapter()

getMyUSBDevice(myUSBSA['']