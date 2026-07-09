package com.acme.maps;
import java.util.List;
import com.acme.util.HexUtil;
import com.acme.logger.LogWriter;
public class Table {
    private int memoryAddress;
    public void populate() { HexUtil.parse("ff"); LogWriter.log("populated"); }
}
